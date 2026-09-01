"""
Splitwise service layer.

- OAuth connect / disconnect (stores only the access token on UserProfile).
- Live proxying (client_for) — friends/groups/expenses are never persisted.
- Push: turn a Traxen transaction into a Splitwise expense (create_expense).
- Incoming import: turn Splitwise expenses the user is part of into Traxen
  transactions for the user's owed share, deduped by splitwise_expense_id.
"""
import logging
from decimal import Decimal

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from transaction.models import Transaction
from . import client as sw

logger = logging.getLogger(__name__)

TWO_DP = Decimal('0.01')


def get_profile(user):
    return getattr(user, 'profile', None)


def is_connected(user):
    p = get_profile(user)
    return bool(p and p.splitwise_access_token)


def client_for(user):
    p = get_profile(user)
    if not p or not p.splitwise_access_token:
        raise sw.SplitwiseError('Splitwise is not connected for this user', 400)
    return sw.SplitwiseClient(p.splitwise_access_token)


# ---- OAuth connect --------------------------------------------------------

def connect_url(state):
    return sw.authorize_url(state)


SPLITWISE_ACCOUNT_NAME = 'Splitwise'


def get_or_create_splitwise_account(user):
    """The 'Splitwise' account every imported Splitwise expense is booked against.

    Splitwise spend isn't a bank movement, so it gets its own account rather than
    polluting a real one — that keeps it visible/filterable as a payment source
    while leaving bank balances untouched. Balance stays 0 and is never mutated
    here (all balance changes go through transaction_creator).
    """
    from account.models import Account, AccountType
    acc_type, _ = AccountType.objects.get_or_create(
        name=SPLITWISE_ACCOUNT_NAME,
        defaults={'description': 'Expenses shared via Splitwise', 'icon': '🤝'},
    )
    account, _ = Account.objects.get_or_create(
        user=user,
        name=SPLITWISE_ACCOUNT_NAME,
        defaults={
            'type': acc_type,
            'current_balance': Decimal('0.00'),
            'is_active': True,
            'description': 'Expenses shared with friends via Splitwise',
        },
    )
    return account


def complete_connection(user, code):
    """Exchange the OAuth code and store the token + Splitwise user id."""
    token = sw.exchange_code_for_token(code)
    profile = get_profile(user)
    profile.splitwise_access_token = token
    me = sw.SplitwiseClient(token).get_current_user()
    if me and me.get('id'):
        profile.splitwise_user_id = me['id']
    profile.save(update_fields=['splitwise_access_token', 'splitwise_user_id', 'updated_at'])
    # Connecting provisions the Splitwise account up-front, so it shows as a payment
    # source even before the first sync.
    get_or_create_splitwise_account(user)
    return me


def disconnect(user):
    profile = get_profile(user)
    profile.splitwise_access_token = ''
    profile.splitwise_user_id = None
    profile.save(update_fields=['splitwise_access_token', 'splitwise_user_id', 'updated_at'])


# ---- Push: split a Traxen transaction out to Splitwise --------------------

def split_transaction(user, transaction, participants, group_id=0, cost=None, description=None):
    """
    Create a Splitwise expense from a Traxen transaction.

    cost: the amount to actually split (defaults to the transaction amount). May be
    LESS than what the user paid — e.g. paid ₹500 but only ₹400 is shared.
    participants: list of {"user_id": <splitwise id>, "owed_share": "12.50"} whose
    owed_share values (including the current user's own share) must sum to `cost`.
    The current user is treated as the payer of the full cost.
    """
    client = client_for(user)
    cost = Decimal(str(cost if cost is not None else transaction.amount)).quantize(TWO_DP)
    profile = get_profile(user)
    payer_id = profile.splitwise_user_id
    if not payer_id:
        raise sw.SplitwiseError('Missing Splitwise user id — reconnect Splitwise', 400)

    payload = {
        'cost': str(cost),
        'description': description or transaction.description
        or transaction.merchant_raw or 'Traxen expense',
        'group_id': group_id or 0,
        'currency_code': 'INR',
    }
    users, payer_owed = _build_users(payer_id, cost, participants)
    for i, u in enumerate(users):
        payload[f'users__{i}__user_id'] = u['user_id']
        payload[f'users__{i}__paid_share'] = u['paid_share']
        payload[f'users__{i}__owed_share'] = u['owed_share']

    # Editing an existing split updates it in place (no duplicate on Splitwise).
    if transaction.splitwise_expense_id:
        expense = client.update_expense(transaction.splitwise_expense_id, payload)
    else:
        expense = client.create_expense(payload)
    if expense and expense.get('id'):
        transaction.splitwise_expense_id = expense['id']
        # What the transaction really cost this user. Two parts, and missing the first is
        # the easy mistake: anything NOT put into the split (amount - cost) was never
        # shared, so it is entirely theirs, on top of their share of what was split.
        # Pay 5000, split only 4000 of it and owe 1000 of that -> 1000 + 1000 = 2000.
        unsplit = (Decimal(str(transaction.amount)) - cost).quantize(TWO_DP)
        if unsplit < 0:
            # Splitting MORE than the transaction (a shared bill paid partly in cash, say).
            # The user's share is then just their share; there is no unsplit remainder.
            unsplit = Decimal('0.00')
        transaction.user_share_amount = (unsplit + payer_owed).quantize(TWO_DP)
        transaction.save(update_fields=[
            'splitwise_expense_id', 'user_share_amount', 'updated_at',
        ])
    return expense


def _build_users(payer_id, cost, participants):
    """The payer covers the full cost; everyone owes their own share.

    Returns (users, payer_owed) — the payer's own share is needed by the caller to record
    what the transaction actually cost this user, not just what left their account.
    """
    users = []
    payer_owed = Decimal('0.00')
    for p in participants:
        uid = int(p['user_id'])
        owed = Decimal(str(p.get('owed_share', '0'))).quantize(TWO_DP)
        if uid == payer_id:
            payer_owed = owed
        else:
            users.append({'user_id': uid, 'paid_share': '0.00', 'owed_share': str(owed)})
    users.insert(0, {
        'user_id': payer_id,
        'paid_share': str(cost),
        'owed_share': str(payer_owed),
    })
    return users, payer_owed


# ---- Incoming import: Splitwise expenses -> Traxen transactions -----------

def sync_incoming(user, limit=100):
    """
    Import Splitwise expenses the user is part of into Traxen as expense
    transactions for the user's owed share. Deduped by splitwise_expense_id.
    """
    profile = get_profile(user)
    if not profile or not profile.splitwise_access_token:
        raise sw.SplitwiseError('Splitwise is not connected for this user', 400)
    client = sw.SplitwiseClient(profile.splitwise_access_token)

    sw_user_id = profile.splitwise_user_id
    if not sw_user_id:
        me = client.get_current_user()
        sw_user_id = me.get('id') if me else None

    updated_after = profile.splitwise_last_sync.isoformat() if profile.splitwise_last_sync else None
    expenses = client.get_expenses(updated_after=updated_after, limit=limit)

    imported = skipped = 0
    for exp in expenses:
        if _import_one_expense(user, sw_user_id, exp):
            imported += 1
        else:
            skipped += 1

    profile.splitwise_user_id = sw_user_id
    profile.splitwise_last_sync = timezone.now()
    profile.save(update_fields=['splitwise_user_id', 'splitwise_last_sync', 'updated_at'])
    return {'imported': imported, 'skipped': skipped}


def _category_for_expense(description, exp):
    """Pick a Category for an imported Splitwise expense.

    Splitwise-imported spend used to land as "Uncategorized". Derive it instead —
    first from the expense DESCRIPTION (the text the user actually typed, e.g.
    "Dinner at Toit"), then from Splitwise's own category name as a secondary hint,
    and finally fall back to General Expense so nothing stays uncategorized.

    Uses the same keyword categorizer as the SMS pipeline, so a Splitwise expense
    and a bank SMS for the same kind of spend land in the SAME category — which is
    what lets budget line items pick both up.
    """
    from sms_parser.transaction_creator import categorize_from_text, global_category

    cat = categorize_from_text(description or '')
    if cat is None:
        sw_cat = ((exp.get('category') or {}).get('name') or '') if isinstance(exp, dict) else ''
        if sw_cat:
            cat = categorize_from_text(sw_cat)
    if cat is None:
        cat = global_category('General Expense', '💰')
    return cat


def _import_one_expense(user, sw_user_id, exp):
    """Create a Traxen transaction for the user's owed share of one expense."""
    exp_id = exp.get('id')
    if not exp_id or exp.get('deleted_at') or exp.get('payment'):
        return False
    if Transaction.objects.filter(user=user, splitwise_expense_id=exp_id).exists():
        return False

    my_share = None
    for u in exp.get('users', []):
        if (u.get('user') or {}).get('id') == sw_user_id:
            my_share = u
            break
    if not my_share:
        return False

    paid = Decimal(str(my_share.get('paid_share') or '0')).quantize(TWO_DP)
    if paid > 0:
        # "Someone else paid" only: if the user paid any of it, that spend is
        # already captured by their bank/SMS feed — importing would double-count.
        return False

    owed = Decimal(str(my_share.get('owed_share') or '0')).quantize(TWO_DP)
    if owed <= 0:
        # User owes nothing on this expense — nothing to record.
        return False

    date = parse_datetime(exp.get('date') or '') or timezone.now()
    description = exp.get('description') or 'Splitwise expense'
    Transaction.objects.create(
        user=user,
        # Booked against the dedicated Splitwise account. Its balance is never
        # mutated, so bank balances stay correct while the spend is still
        # attributable to a payment source.
        account=get_or_create_splitwise_account(user),
        category=_category_for_expense(description, exp),
        transaction_type='expense',
        amount=owed,
        description=description,
        merchant_raw='Splitwise',
        date=date,
        is_auto=True,
        need_or_want='want',
        splitwise_expense_id=exp_id,
    )
    return True
