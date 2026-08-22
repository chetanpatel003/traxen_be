"""
Self-profile (Settings screen) and manual balance adjustment.

Deliberately keyed on ``request.user`` rather than a ``user_id`` in the URL — the older
``/api/auth/profile/<user_id>/`` route trusts the id it is given, and nothing here should
extend that pattern.
"""
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from account.goal_models import Goal
from account.models import Account, UserProfile
from account.money_sources import CASH, account_to_source
from transaction.models import Budget, Transaction


def _display_name(user):
    full = f'{user.first_name} {user.last_name}'.strip()
    return full or user.username


def _profile_payload(user):
    # Queried, not `user.profile`: account.signals writes user.profile on every User.save(),
    # leaving a cached instance that can be older than the row it came from.
    profile = UserProfile.objects.filter(user=user).first()
    today = timezone.now().date()

    active_goals = Goal.objects.filter(user=user, status__in=['active', 'paused']).count()
    active_budgets = Budget.objects.filter(user=user, is_active=True).filter(
        Q(end_date__gte=today) | Q(end_date__isnull=True)).count()
    # "Accounts & Cards" counts real payment sources — cash is manual and Splitwise is an
    # integration, so neither belongs in that number.
    sources = [account_to_source(a) for a in
               Account.objects.filter(user=user, is_active=True).select_related('type')]
    accounts_and_cards = sum(1 for s in sources
                             if s['source_type'] in ('BANK_ACCOUNT', 'CREDIT_CARD'))

    return {
        'user_id': user.id,
        'name': _display_name(user),
        'first_name': user.first_name,
        'last_name': user.last_name,
        'email': user.email,
        'phone_number': getattr(profile, 'phone_number', '') or '',
        'email_verified': bool(getattr(profile, 'email_verified', False)),
        'phone_verified': bool(getattr(profile, 'phone_verified', False)),
        'profile_picture': getattr(profile, 'profile_picture', '') or '',
        'sync_enabled': bool(getattr(profile, 'sync_enabled', False)),
        'splitwise_connected': bool(getattr(profile, 'splitwise_access_token', '')),
        'stats': {
            'streak_days': getattr(profile, 'streak_count', 0) or 0,
            'longest_streak': getattr(profile, 'longest_streak', 0) or 0,
            'active_goals': active_goals,
            'active_budgets': active_budgets,
            'accounts_and_cards': accounts_and_cards,
        },
    }


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def me_view(request):
    """
    GET   /api/auth/me/ — the signed-in user's profile plus the Settings header counts.
    PATCH /api/auth/me/ — { name?, email?, phone_number?, sync_enabled? }
    """
    user = request.user
    if request.method == 'GET':
        return Response(_profile_payload(user))

    data = request.data
    # Read the profile fresh. account.signals saves user.profile on every User.save(),
    # which leaves a CACHED instance on the user object — writing that back could undo
    # changes made elsewhere in the same request.
    profile = UserProfile.objects.filter(user=user).first()
    user_fields = []
    email_changed = False

    if 'name' in data:
        name = (data.get('name') or '').strip()
        if not name:
            return Response({'error': 'Name cannot be empty.', 'code': 'INVALID_NAME'},
                            status=status.HTTP_400_BAD_REQUEST)
        first, _, last = name.partition(' ')
        user.first_name, user.last_name = first, last.strip()
        user_fields += ['first_name', 'last_name']

    if 'email' in data:
        email = (data.get('email') or '').strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(id=user.id).exists():
            return Response({'error': 'That email is already in use.', 'code': 'EMAIL_TAKEN'},
                            status=status.HTTP_400_BAD_REQUEST)
        if email != (user.email or '').lower():
            user.email = email
            user_fields.append('email')
            email_changed = True
            # Changing the address invalidates the old verification.
            if profile:
                profile.email_verified = False

    if user_fields:
        user.save(update_fields=list(set(user_fields)))

    if profile:
        profile_fields = []
        if 'phone_number' in data:
            phone = (data.get('phone_number') or '').strip()
            if phone != (profile.phone_number or ''):
                profile.phone_number = phone
                profile.phone_verified = False  # a new number is unverified
                profile_fields += ['phone_number', 'phone_verified']
        if 'sync_enabled' in data:
            profile.sync_enabled = bool(data.get('sync_enabled'))
            profile_fields.append('sync_enabled')
        if email_changed:
            profile_fields.append('email_verified')
        if profile_fields:
            profile.save(update_fields=list(set(profile_fields)) + ['updated_at'])

    # Drop any cached profile so the response reflects what was actually written.
    user.refresh_from_db()
    return Response(_profile_payload(user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def adjust_balance_view(request, pk):
    """
    POST /api/accounts/<pk>/adjust-balance/ — { balance, note?, date? }

    Sets an account to a balance the user has counted themselves. The difference is
    recorded as a normal adjustment Transaction rather than being written straight onto
    the account, because every balance change in this codebase goes through transaction
    creation — that is what keeps the balance explainable by its own history instead of
    silently drifting from it.
    """
    account = Account.objects.filter(user=request.user, id=pk, is_active=True).first()
    if not account:
        return Response({'error': 'Account not found', 'code': 'NOT_FOUND'},
                        status=status.HTTP_404_NOT_FOUND)

    try:
        new_balance = Decimal(str(request.data.get('balance'))).quantize(Decimal('0.01'))
    except (InvalidOperation, TypeError):
        return Response({'error': 'A valid balance is required.', 'code': 'INVALID_BALANCE'},
                        status=status.HTTP_400_BAD_REQUEST)

    current = Decimal(str(account.current_balance or 0)).quantize(Decimal('0.01'))
    delta = new_balance - current
    if delta == 0:
        return Response({'account': account_to_source(account), 'transaction_id': None,
                         'adjusted': '0.00'})

    when = timezone.now()
    raw_date = request.data.get('date')
    if raw_date:
        parsed = timezone.datetime.fromisoformat(str(raw_date)[:19].replace('Z', '')) \
            if 'T' in str(raw_date) else timezone.datetime.combine(
                timezone.datetime.strptime(str(raw_date)[:10], '%Y-%m-%d').date(),
                timezone.datetime.min.time())
        when = timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed

    note = (request.data.get('note') or '').strip() or 'Balance adjustment'
    txn = Transaction.objects.create(
        user=request.user,
        account=account,
        transaction_type='income' if delta > 0 else 'expense',
        amount=abs(delta),
        description=note,
        date=when,
        is_auto=False,
    )
    # Mirrors transaction_creator: the balance moves as a consequence of the transaction.
    account.current_balance = new_balance
    account.save(update_fields=['current_balance', 'updated_at'])

    return Response({
        'account': account_to_source(account),
        'transaction_id': txn.id,
        'adjusted': str(delta),
    }, status=status.HTTP_201_CREATED)
