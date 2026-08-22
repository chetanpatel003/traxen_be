"""
FCM push delivery via firebase-admin.

PLACEHOLDER MODE: if firebase-admin isn't installed, or no credentials are
configured (settings.FIREBASE_CREDENTIALS path / FIREBASE_CREDENTIALS_JSON),
this logs the payload and returns without sending. That lets the whole
notification pipeline run end-to-end in development without a real Firebase
project — flip it on later by adding the service-account credentials.
"""
import json
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

# Android notification channel used for transaction alerts (must match the app).
DEFAULT_CHANNEL = 'transactions'

_app = None
_init_attempted = False


def _get_app():
    """Lazily initialise the Firebase Admin app. Returns None in placeholder mode."""
    global _app, _init_attempted
    if _init_attempted:
        return _app
    _init_attempted = True

    try:
        import firebase_admin
        from firebase_admin import credentials
    except ImportError:
        logger.warning("firebase-admin not installed — push notifications run in PLACEHOLDER mode.")
        return None

    cred_json = getattr(settings, 'FIREBASE_CREDENTIALS_JSON', '') or ''
    cred_path = getattr(settings, 'FIREBASE_CREDENTIALS', '') or ''
    try:
        if cred_json:
            cred = credentials.Certificate(json.loads(cred_json))
        elif cred_path:
            cred = credentials.Certificate(cred_path)
        else:
            logger.warning("FIREBASE_CREDENTIALS not configured — push notifications run in PLACEHOLDER mode.")
            return None
        _app = firebase_admin.initialize_app(cred)
        logger.info("Firebase Admin initialised for push notifications.")
    except Exception as e:
        logger.error(f"Firebase init failed ({e}); running in PLACEHOLDER mode.")
        _app = None
    return _app


def send_to_tokens(tokens, title, body, data=None, channel=DEFAULT_CHANNEL):
    """
    Send a data+notification push to a list of FCM tokens.

    Returns (success_count, failure_count, invalid_tokens). In placeholder mode
    returns (0, 0, []) after logging the payload.

    The `data` dict is delivered to the client so it can deep-link / render
    inline actions (e.g. edit-transaction). All values are coerced to strings
    because FCM data payloads are string-only.
    """
    tokens = [t for t in (tokens or []) if t]
    data = {k: str(v) for k, v in (data or {}).items()}

    app = _get_app()
    if app is None or not tokens:
        logger.info(f"[PUSH PLACEHOLDER] title={title!r} body={body!r} data={data} tokens={len(tokens)}")
        return 0, 0, []

    from firebase_admin import messaging

    # HYBRID notification + data. The trade-off, deliberately chosen for reliability:
    #
    #   * With a `notification` block Android displays the message ITSELF, even when the
    #     app is backgrounded/quit and no app code can run. The client's
    #     setBackgroundMessageHandler does NOT fire, so there are no inline action
    #     buttons in that state.
    #   * A data-only message is the opposite: the app must render it, which gives the
    #     Need/Want/Add-note actions everywhere — but if the app can't be started
    #     (killed, battery-restricted, or simply an older build with no background
    #     handler) NOTHING is shown at all.
    #
    # Being seen matters more than the buttons, so we send both. In the FOREGROUND
    # Android does not auto-display, so onMessage still renders it via Notifee with the
    # full actions — no duplicate. `data` is always included so the client has the
    # transaction context in every state.
    payload = {**data, 'title': str(title), 'body': str(body), 'channel': str(channel)}
    message = messaging.MulticastMessage(
        tokens=tokens,
        data=payload,
        notification=messaging.Notification(title=title, body=body),
        android=messaging.AndroidConfig(
            priority='high',
            notification=messaging.AndroidNotification(
                channel_id=channel,
                color='#3A7DFF',
                default_sound=True,
            ),
        ),
    )

    try:
        resp = messaging.send_each_for_multicast(message)
    except Exception as e:
        logger.error(f"FCM multicast send failed: {e}")
        return 0, len(tokens), []

    invalid = []
    for idx, r in enumerate(resp.responses):
        if not r.success:
            invalid_reason = _is_dead_token(r.exception)
            logger.warning(
                "FCM send failed for token ...%s: %s%s",
                tokens[idx][-10:], r.exception,
                ' (token is dead, deactivating)' if invalid_reason else '',
            )
            if invalid_reason:
                invalid.append(tokens[idx])
    return resp.success_count, resp.failure_count, invalid


def _is_dead_token(exc) -> bool:
    """True when FCM says this token can never receive again (app uninstalled or
    reinstalled, so a new token was issued).

    firebase-admin raises UnregisteredError / SenderIdMismatchError; matching only
    the lowercase-hyphenated strings missed those, so dead tokens were never
    deactivated and every push to that device kept failing silently.
    """
    if exc is None:
        return False
    blob = f"{type(exc).__name__} {getattr(exc, 'code', '') or ''} {exc}".lower()
    normalized = ''.join(ch for ch in blob if ch.isalnum())
    return any(k in normalized for k in (
        'unregistered',        # UnregisteredError / NotRegistered
        'notregistered',
        'invalidregistrationtoken',
        'invalidargument',     # malformed token
        'senderidmismatch',    # token belongs to another Firebase project
    ))
