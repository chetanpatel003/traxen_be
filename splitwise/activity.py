"""
Splitwise net balance and activity, shaped for the Traxen "money source" screens.

Both read live through the existing client — nothing is stored and no Traxen transactions
are created, so the Splitwise screen can never invent records or drift from Splitwise
itself (spec §63).

Sign convention throughout, from the user's point of view:
    positive  -> money is coming TO the user   ("owes you")
    negative  -> money is going FROM the user  ("you owe")
"""
from decimal import Decimal

from django.utils.dateparse import parse_datetime

from . import client as sw
from . import services

TWO_DP = Decimal('0.01')


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value or '0'))
    except Exception:
        return Decimal('0')


def _my_user_id(profile, client):
    """The user's Splitwise id, fetched and cached on the profile the first time."""
    sw_user_id = getattr(profile, 'splitwise_user_id', None)
    if sw_user_id:
        return sw_user_id
    me = client.get_current_user()
    sw_user_id = (me or {}).get('id')
    if sw_user_id and profile:
        profile.splitwise_user_id = sw_user_id
        profile.save(update_fields=['splitwise_user_id', 'updated_at'])
    return sw_user_id


def net_balance(user) -> dict:
    """
    Overall position across all friends.

    Splitwise already maintains a per-friend balance, so this sums those rather than
    recomputing anything from expenses (spec §8: use the existing balance).
    """
    client = services.client_for(user)
    friends = client.get_friends() or []

    owed_to_you = Decimal('0.00')
    you_owe = Decimal('0.00')
    for friend in friends:
        # A friend can carry balances in several currencies; we present INR only.
        amount = sum((_dec(b.get('amount')) for b in (friend.get('balance') or [])
                      if (b.get('currency_code') or 'INR').upper() == 'INR'), Decimal('0.00'))
        if amount > 0:
            owed_to_you += amount
        elif amount < 0:
            you_owe += -amount

    net = owed_to_you - you_owe
    if net > 0:
        state, headline = 'owes_you', "You're owed"
    elif net < 0:
        state, headline = 'you_owe', 'You owe'
    else:
        state, headline = 'settled', 'Settled'

    return {
        'connected': True,
        'state': state,
        'headline': headline,
        'net': str(abs(net).quantize(TWO_DP)),
        'net_signed': str(net.quantize(TWO_DP)),
        'you_owe': str(you_owe.quantize(TWO_DP)),
        'owed_to_you': str(owed_to_you.quantize(TWO_DP)),
        'currency': 'INR',
    }


def _describe(exp, sw_user_id):
    """Project one Splitwise expense into an activity row from the user's perspective."""
    if exp.get('deleted_at'):
        return None

    my_share = None
    for u in exp.get('users', []):
        if (u.get('user') or {}).get('id') == sw_user_id:
            my_share = u
            break
    if not my_share:
        return None

    paid = _dec(my_share.get('paid_share'))
    owed = _dec(my_share.get('owed_share'))
    net = paid - owed  # >0: user fronted money; <0: user owes

    # Who the row is "with": the payer if someone else paid, otherwise the largest debtor.
    payer = next((u for u in exp.get('users', [])
                  if _dec(u.get('paid_share')) > 0), None)
    payer_user = (payer or {}).get('user') or {}
    payer_name = ' '.join(filter(None, [payer_user.get('first_name'),
                                        payer_user.get('last_name')])).strip()
    payer_is_me = payer_user.get('id') == sw_user_id

    if net < 0:
        direction = 'you_owe'
        subtitle = f'You owe {payer_name}' if payer_name else 'You owe'
    elif net > 0:
        direction = 'owes_you'
        others = [u for u in exp.get('users', [])
                  if (u.get('user') or {}).get('id') != sw_user_id and _dec(u.get('owed_share')) > 0]
        if len(others) == 1:
            other = others[0].get('user') or {}
            who = ' '.join(filter(None, [other.get('first_name'), other.get('last_name')])).strip()
            subtitle = f'{who} owes you' if who else 'Owes you'
        else:
            subtitle = f'{len(others)} people owe you' if others else 'Owes you'
    else:
        direction = 'settled'
        subtitle = 'Settled'

    group = exp.get('group') or {}
    date = parse_datetime(exp.get('date') or '')
    return {
        'id': exp.get('id'),
        'description': exp.get('description') or 'Splitwise expense',
        'subtitle': subtitle,
        'date': date.isoformat() if date else None,
        'direction': direction,
        'amount': str(abs(net).quantize(TWO_DP)),
        'amount_signed': str(net.quantize(TWO_DP)),
        'cost': str(_dec(exp.get('cost')).quantize(TWO_DP)),
        'your_share': str(owed.quantize(TWO_DP)),
        'paid_by': 'You' if payer_is_me else (payer_name or None),
        'group_name': group.get('name') or None,
        'category': ((exp.get('category') or {}).get('name')) or None,
        'currency': exp.get('currency_code') or 'INR',
        # Splitwise does not expose a per-expense settled flag; a zero net position for
        # this user is the honest equivalent and is labelled as such rather than guessed.
        'settled': direction == 'settled',
    }


def activity(user, date_from=None, date_to=None, direction='all', limit=100) -> dict:
    """
    Activity rows plus a period summary.

    `date_from` / `date_to` are ISO dates (inclusive). `direction` is one of
    all | you_owe | owes_you | settled, matching the screen's tabs.
    """
    profile = services.get_profile(user)
    client = services.client_for(user)
    sw_user_id = _my_user_id(profile, client)
    if not sw_user_id:
        raise sw.SplitwiseError('Could not identify the Splitwise account', 400)

    rows = []
    for exp in client.get_expenses(limit=limit) or []:
        if exp.get('payment'):
            continue  # settle-up transfers are not spending activity
        row = _describe(exp, sw_user_id)
        if not row:
            continue
        if row['date']:
            day = row['date'][:10]
            if date_from and day < date_from:
                continue
            if date_to and day > date_to:
                continue
        rows.append(row)

    you_owe = sum((_dec(r['amount']) for r in rows if r['direction'] == 'you_owe'), Decimal('0.00'))
    owed_to_you = sum((_dec(r['amount']) for r in rows if r['direction'] == 'owes_you'), Decimal('0.00'))
    settled_count = sum(1 for r in rows if r['direction'] == 'settled')

    if direction and direction != 'all':
        rows = [r for r in rows if r['direction'] == direction]

    return {
        'activity': rows,
        'summary': {
            'you_owe': str(you_owe.quantize(TWO_DP)),
            'owed_to_you': str(owed_to_you.quantize(TWO_DP)),
            'settled_count': settled_count,
            'count': len(rows),
        },
    }
