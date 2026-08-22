"""
Splitwise endpoints (mounted under /api/splitwise/).

Reads proxy Splitwise live; nothing but the access token is stored. The OAuth
callback is public (it's the browser redirect target); everything else requires
an authenticated Traxen user.
"""
import secrets

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from transaction.models import Transaction
from . import activity as activity_service
from . import client as sw
from . import services

STATE_TTL = 600  # seconds an OAuth state stays valid


def _err(e):
    code = getattr(e, 'status', None) or 400
    if code == 401:
        code = 400  # a bad Splitwise token is a connection problem, not our auth
    return Response({'error': str(e), 'detail': getattr(e, 'payload', None)}, status=code)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def status_view(request):
    profile = getattr(request.user, 'profile', None)
    return Response({
        'connected': services.is_connected(request.user),
        'configured': sw.is_configured(),
        'splitwise_user_id': getattr(profile, 'splitwise_user_id', None),
        'last_sync': getattr(profile, 'splitwise_last_sync', None),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def connect_view(request):
    if not sw.is_configured():
        return Response({'error': 'Splitwise is not configured on the server'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)
    state = f'{request.user.id}:{secrets.token_urlsafe(16)}'
    cache.set(f'sw_state:{state}', request.user.id, timeout=STATE_TTL)
    return Response({'authorize_url': services.connect_url(state)})


def _return_to_app_page(result):
    """
    HTML page shown in the browser after the OAuth redirect. It deep-links straight
    back into the Traxen app (so the user doesn't have to tap anything), and falls
    back to a tappable link if the automatic open is blocked.
    """
    target = f'{settings.SPLITWISE_APP_REDIRECT}?status={result}'
    heading = 'Connected to Splitwise ✅' if result == 'connected' else 'Connection failed'
    sub = ('You can return to Traxen now.' if result == 'connected'
           else 'Please reopen Traxen and try connecting again.')
    html = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Traxen &amp; Splitwise</title>
<script>window.location.href = "{target}";</script>
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#0A1220;color:#fff;
display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0;text-align:center}}
.c{{padding:24px}}a{{color:#3A7DFF;font-weight:600;text-decoration:none;font-size:16px}}
h2{{margin:0 0 8px}}p{{color:#94A3B8}}</style></head>
<body><div class="c"><h2>{heading}</h2><p>{sub}</p>
<p><a href="{target}">Return to Traxen</a></p></div></body></html>"""
    return HttpResponse(html)


@api_view(['GET'])
def callback_view(request):
    """OAuth redirect target. Splitwise sends ?code & ?state here."""
    code = request.GET.get('code')
    state = request.GET.get('state')
    user_id = cache.get(f'sw_state:{state}') if state else None
    if not code or not user_id:
        return _return_to_app_page('error')
    try:
        user = User.objects.get(id=user_id)
        services.complete_connection(user, code)
    except (User.DoesNotExist, sw.SplitwiseError):
        return _return_to_app_page('error')
    cache.delete(f'sw_state:{state}')
    return _return_to_app_page('connected')


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def disconnect_view(request):
    services.disconnect(request.user)
    return Response({'connected': False})


# ---- Live proxy (never stored) -------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def me_view(request):
    try:
        return Response(services.client_for(request.user).get_current_user())
    except sw.SplitwiseError as e:
        return _err(e)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def friends_view(request):
    try:
        return Response({'friends': services.client_for(request.user).get_friends()})
    except sw.SplitwiseError as e:
        return _err(e)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def groups_view(request):
    try:
        return Response({'groups': services.client_for(request.user).get_groups()})
    except sw.SplitwiseError as e:
        return _err(e)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def expenses_view(request):
    try:
        limit = int(request.GET.get('limit', 50))
        return Response({'expenses': services.client_for(request.user).get_expenses(limit=limit)})
    except (ValueError, sw.SplitwiseError) as e:
        return _err(e if isinstance(e, sw.SplitwiseError) else sw.SplitwiseError('Invalid limit', 400))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def expense_detail_view(request, expense_id):
    """One Splitwise expense — used to pre-fill the Edit-split screen."""
    try:
        return Response(services.client_for(request.user).get_expense(expense_id))
    except sw.SplitwiseError as e:
        return _err(e)


# ---- Push: split a transaction -------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def split_transaction_view(request, pk):
    try:
        txn = Transaction.objects.get(pk=pk, user=request.user)
    except Transaction.DoesNotExist:
        return Response({'error': 'Transaction not found'}, status=404)

    participants = request.data.get('participants') or []
    if not participants:
        return Response({'error': 'participants is required'}, status=400)
    try:
        expense = services.split_transaction(
            request.user, txn, participants,
            group_id=request.data.get('group_id', 0),
            cost=request.data.get('cost'),
            description=request.data.get('description'),
        )
    except sw.SplitwiseError as e:
        return _err(e)
    return Response({'expense': expense, 'splitwise_expense_id': txn.splitwise_expense_id})


# ---- Incoming import ------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def sync_view(request):
    try:
        return Response(services.sync_incoming(request.user))
    except sw.SplitwiseError as e:
        return _err(e)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def balance_view(request):
    """
    GET /api/splitwise/balance/ — the user's overall Splitwise position.

    Returns `connected: False` rather than an error when Splitwise isn't set up, so the
    Home carousel can decide whether to show the tile without treating it as a failure.
    """
    if not services.is_connected(request.user):
        return Response({'connected': False, 'configured': sw.is_configured()})
    try:
        return Response(activity_service.net_balance(request.user))
    except sw.SplitwiseError as e:
        return _err(e)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def activity_view(request):
    """
    GET /api/splitwise/activity/?date_from=&date_to=&direction=&limit=

    Period-aware activity for the Splitwise detail screen. `direction` is one of
    all | you_owe | owes_you | settled.
    """
    if not services.is_connected(request.user):
        return Response({'connected': False, 'activity': [], 'summary': {}})
    try:
        limit = min(int(request.GET.get('limit', 100)), 200)
    except ValueError:
        limit = 100
    try:
        payload = activity_service.activity(
            request.user,
            date_from=request.GET.get('date_from') or None,
            date_to=request.GET.get('date_to') or None,
            direction=(request.GET.get('direction') or 'all').lower(),
            limit=limit,
        )
        payload['connected'] = True
        return Response(payload)
    except sw.SplitwiseError as e:
        return _err(e)
