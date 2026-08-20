"""
Google Sign-In token verification.

The mobile app runs Google Sign-In natively, obtains an ID token (a signed JWT),
and sends it to POST /api/auth/google/. This module verifies that token's
signature, issuer, expiry, and audience, then returns the trusted identity claims.

Verification strategy:
  1. google-auth library (offline, caches Google's public keys) — preferred.
  2. Fallback: Google's tokeninfo HTTP endpoint (uses `requests`, already a dep)
     — so the endpoint works even before google-auth is installed on a host.

Accepted audiences (OAuth client IDs) come from settings.GOOGLE_OAUTH_CLIENT_IDS.
NOTE for Android: when Google Sign-In is configured with a serverClientId, the
returned ID token's `aud` is the *Web* client ID — include that Web client ID in
GOOGLE_OAUTH_CLIENT_IDS (along with iOS client id if you add iOS later).
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

GOOGLE_ISSUERS = {'accounts.google.com', 'https://accounts.google.com'}


class GoogleTokenError(Exception):
    """Raised when a Google ID token is missing, invalid, expired, or has a wrong audience."""


def _allowed_client_ids():
    ids = getattr(settings, 'GOOGLE_OAUTH_CLIENT_IDS', []) or []
    return [c for c in ids if c]


def verify_google_id_token(token):
    """
    Verify a Google ID token and return trusted claims:
      { 'sub', 'email', 'email_verified', 'name', 'given_name', 'family_name', 'picture' }
    Raises GoogleTokenError on any failure.
    """
    if not token or not isinstance(token, str):
        raise GoogleTokenError('Missing Google ID token')

    allowed = _allowed_client_ids()
    if not allowed:
        logger.error('GOOGLE_OAUTH_CLIENT_IDS not configured; cannot verify Google tokens')
        raise GoogleTokenError('Google Sign-In is not configured on the server')

    idinfo = _verify_with_google_auth(token)
    if idinfo is None:
        idinfo = _verify_with_tokeninfo(token)

    # Issuer must be Google.
    if idinfo.get('iss') not in GOOGLE_ISSUERS:
        raise GoogleTokenError('Invalid token issuer')

    # Audience must be one of our own OAuth client IDs — proves the token was
    # minted for THIS app, not some other Google client.
    if idinfo.get('aud') not in allowed:
        logger.warning('Google token audience %r not in allowed client IDs', idinfo.get('aud'))
        raise GoogleTokenError('Token was not issued for this app')

    sub = idinfo.get('sub')
    if not sub:
        raise GoogleTokenError('Token missing subject (sub)')

    email = (idinfo.get('email') or '').strip().lower()
    return {
        'sub': sub,
        'email': email,
        'email_verified': str(idinfo.get('email_verified')).lower() in ('true', '1'),
        'name': idinfo.get('name', '') or '',
        'given_name': idinfo.get('given_name', '') or '',
        'family_name': idinfo.get('family_name', '') or '',
        'picture': idinfo.get('picture', '') or '',
    }


def _verify_with_google_auth(token):
    """
    Offline verification using the google-auth library.
    Returns the claims dict, or None if the library isn't installed (→ caller falls back).
    Raises GoogleTokenError if the token itself is invalid.
    """
    try:
        from google.oauth2 import id_token as google_id_token
        from google.auth.transport import requests as google_requests
    except ImportError:
        logger.info('google-auth not installed; falling back to tokeninfo endpoint')
        return None

    try:
        # audience=None here: we validate `aud` ourselves against the allowed
        # list (so multiple client IDs — Android/Web/iOS — are all accepted).
        # Signature, issuer, and expiry ARE still enforced by the library.
        request = google_requests.Request()
        return google_id_token.verify_oauth2_token(token, request, clock_skew_in_seconds=10)
    except ValueError as e:
        logger.warning('google-auth rejected the token: %s', e)
        raise GoogleTokenError('Invalid or expired Google token')


def _verify_with_tokeninfo(token):
    """
    Fallback verification via Google's tokeninfo endpoint. Google validates the
    signature and expiry server-side and returns the decoded claims (or an error).
    Returns the claims dict; raises GoogleTokenError on failure.
    """
    import requests

    try:
        resp = requests.get(
            'https://oauth2.googleapis.com/tokeninfo',
            params={'id_token': token},
            timeout=10,
        )
    except requests.RequestException as e:
        logger.error('tokeninfo request failed: %s', e)
        raise GoogleTokenError('Could not reach Google to verify the token')

    if resp.status_code != 200:
        logger.warning('tokeninfo returned %s: %s', resp.status_code, resp.text[:200])
        raise GoogleTokenError('Invalid or expired Google token')

    try:
        return resp.json()
    except ValueError:
        raise GoogleTokenError('Malformed response from Google')
