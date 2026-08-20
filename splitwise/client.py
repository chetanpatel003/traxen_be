"""
Thin HTTP wrapper around the Splitwise API (v3.0) + OAuth2 helpers.

Nothing is persisted here — callers use the returned JSON live. The only piece of
Splitwise state Traxen ever stores is the per-user access token (on UserProfile).
"""
from urllib.parse import urlencode

import requests
from django.conf import settings

API_BASE = 'https://secure.splitwise.com/api/v3.0'
OAUTH_AUTHORIZE = 'https://secure.splitwise.com/oauth/authorize'
OAUTH_TOKEN = 'https://secure.splitwise.com/oauth/token'

DEFAULT_TIMEOUT = 20


class SplitwiseError(Exception):
    """Raised for any Splitwise-side or connection problem."""

    def __init__(self, message, status=None, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload


def is_configured():
    """True only when the server has Splitwise OAuth credentials set."""
    return bool(settings.SPLITWISE_CLIENT_ID and settings.SPLITWISE_CLIENT_SECRET)


def authorize_url(state):
    params = {
        'response_type': 'code',
        'client_id': settings.SPLITWISE_CLIENT_ID,
        'redirect_uri': settings.SPLITWISE_REDIRECT_URI,
        'state': state,
    }
    return f'{OAUTH_AUTHORIZE}?{urlencode(params)}'


def exchange_code_for_token(code):
    resp = requests.post(
        OAUTH_TOKEN,
        data={
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': settings.SPLITWISE_REDIRECT_URI,
            'client_id': settings.SPLITWISE_CLIENT_ID,
            'client_secret': settings.SPLITWISE_CLIENT_SECRET,
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if resp.status_code != 200:
        raise SplitwiseError('Splitwise token exchange failed', resp.status_code, _safe_json(resp))
    data = resp.json()
    token = data.get('access_token')
    if not token:
        raise SplitwiseError('No access_token in Splitwise response', resp.status_code, data)
    return token


class SplitwiseClient:
    """Authenticated client for one user's Splitwise account."""

    def __init__(self, access_token):
        self.access_token = access_token

    def _headers(self):
        return {'Authorization': f'Bearer {self.access_token}'}

    def _get(self, path, params=None):
        resp = requests.get(f'{API_BASE}/{path}', headers=self._headers(),
                            params=params, timeout=DEFAULT_TIMEOUT)
        return self._handle(resp)

    def _post(self, path, data=None):
        resp = requests.post(f'{API_BASE}/{path}', headers=self._headers(),
                             data=data, timeout=DEFAULT_TIMEOUT)
        return self._handle(resp)

    def _handle(self, resp):
        if resp.status_code == 401:
            raise SplitwiseError('Splitwise token is invalid or was revoked', 401, _safe_json(resp))
        if resp.status_code >= 400:
            raise SplitwiseError('Splitwise API error', resp.status_code, _safe_json(resp))
        return resp.json()

    def get_current_user(self):
        return self._get('get_current_user').get('user')

    def get_friends(self):
        return self._get('get_friends').get('friends', [])

    def get_groups(self):
        return self._get('get_groups').get('groups', [])

    def get_expenses(self, updated_after=None, limit=100, offset=0, group_id=None):
        params = {'limit': limit, 'offset': offset}
        if updated_after:
            params['updated_after'] = updated_after
        if group_id is not None:
            params['group_id'] = group_id
        return self._get('get_expenses', params).get('expenses', [])

    def get_expense(self, expense_id):
        return self._get(f'get_expense/{expense_id}').get('expense')

    def create_expense(self, payload):
        result = self._post('create_expense', payload)
        # create_expense returns {"expenses": [...], "errors": {...}}
        errors = result.get('errors') or {}
        if errors:
            raise SplitwiseError('Splitwise rejected the expense', 400, errors)
        expenses = result.get('expenses', [])
        return expenses[0] if expenses else None

    def update_expense(self, expense_id, payload):
        result = self._post(f'update_expense/{expense_id}', payload)
        errors = result.get('errors') or {}
        if errors:
            raise SplitwiseError('Splitwise rejected the update', 400, errors)
        expenses = result.get('expenses', [])
        return expenses[0] if expenses else None


def _safe_json(resp):
    try:
        return resp.json()
    except ValueError:
        return {'text': resp.text[:500]}
