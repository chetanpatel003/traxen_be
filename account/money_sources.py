"""
The unified "where is my money?" view: bank accounts, credit cards, Splitwise and cash
presented as one ordered list of money sources.

This is a projection over models that already exist — it stores nothing and creates no
transactions. Account names arrive from SMS auto-discovery as "HDFC *6944", so the
institution and the masked identifier are parsed out of the name here rather than being
stored twice.

PRIVACY: a source only ever exposes the LAST FOUR digits, and only in already-masked form.
Account names are the sole source of digits and the parser below is the only thing that
reads them, so there is exactly one place where that guarantee can be checked.
"""
import re
from decimal import Decimal

from .models import Account
from .cash_models import CashCategory

# Source types (spec §42).
BANK_ACCOUNT = 'BANK_ACCOUNT'
CREDIT_CARD = 'CREDIT_CARD'
SPLITWISE = 'SPLITWISE'
CASH = 'CASH'

# AccountType.name -> source type. Anything unrecognised is treated as a bank account,
# which is the safer default: it shows a balance rather than an "outstanding" figure.
_TYPE_MAP = {
    'credit': CREDIT_CARD,
    'credit card': CREDIT_CARD,
    'card': CREDIT_CARD,
    'splitwise': SPLITWISE,
    'cash': CASH,
}

# Institutions we can brand. `key` drives the client's logo/colour lookup; matching is on
# the leading word of the account name, which is what auto-discovery puts there.
_INSTITUTIONS = [
    ('sbi', 'SBI', ('sbi', 'sbiinb', 'state bank')),
    ('hdfc', 'HDFC Bank', ('hdfc', 'hdfcbk')),
    ('icici', 'ICICI Bank', ('icici', 'icicib')),
    ('axis', 'Axis Bank', ('axis', 'axisbk')),
    ('kotak', 'Kotak', ('kotak', 'kotakb')),
    ('idfc', 'IDFC First', ('idfc',)),
    ('yes', 'YES Bank', ('yes', 'yesbnk')),
    ('pnb', 'Punjab National Bank', ('pnb', 'pnbsms')),
    ('bob', 'Bank of Baroda', ('bob', 'baroda')),
    ('canara', 'Canara Bank', ('canara', 'canbnk')),
    ('union', 'Union Bank', ('union', 'unionb')),
    ('indusind', 'IndusInd', ('indusind', 'indus')),
    ('paytm', 'Paytm', ('paytm',)),
    ('phonepe', 'PhonePe', ('phonepe',)),
    ('amazonpay', 'Amazon Pay', ('amazonpay', 'amazon')),
]

# "HDFC *6944", "Axis *1015", "Vm-Cds *2882" -> ("HDFC", "6944")
_NAME_RE = re.compile(r'^\s*(?P<label>.*?)\s*[*xX]+\s*(?P<digits>\d{3,6})\s*$')


def _parse_name(name: str):
    """Split an account name into (display label, last-4 digits or None)."""
    m = _NAME_RE.match(name or '')
    if not m:
        return (name or '').strip(), None
    return m.group('label').strip() or (name or '').strip(), m.group('digits')[-4:]


def _institution(label: str):
    """Map a name label to (brand key, canonical brand name). Unknown -> (None, label)."""
    first = re.split(r'[\s\-_]+', (label or '').strip().lower())
    head = first[0] if first else ''
    for key, display, aliases in _INSTITUTIONS:
        if head in aliases or any(head.startswith(a) for a in aliases):
            return key, display
    return None, label


def _source_type(account: Account) -> str:
    type_name = (account.type.name if account.type else '').strip().lower()
    return _TYPE_MAP.get(type_name, BANK_ACCOUNT)


def account_to_source(account: Account) -> dict:
    """Project one Account into a money source. Never emits more than the last 4 digits."""
    label, digits = _parse_name(account.name)
    stype = _source_type(account)
    key, brand = _institution(label)

    if stype == SPLITWISE:
        display_name = 'Splitwise'
    elif stype == CREDIT_CARD:
        # "HDFC Bank" -> "HDFC Credit Card", so the tile says what it is without the user
        # having to infer it from a colour, and without reading "Bank Credit Card".
        issuer = re.sub(r'\s+Bank$', '', brand, flags=re.IGNORECASE)
        display_name = brand if 'card' in brand.lower() else f'{issuer} Credit Card'
    else:
        display_name = brand

    balance = Decimal(str(account.current_balance or 0))
    source = {
        'source_id': f'account:{account.id}',
        'source_type': stype,
        'account_id': account.id,
        'institution': key,
        'display_name': display_name,
        'masked_identifier': f'••{digits}' if digits else None,
        'balance': str(balance.quantize(Decimal('0.01'))),
        'currency': 'INR',
        'last_updated': account.updated_at.isoformat() if account.updated_at else None,
        'account_type_name': account.type.name if account.type else None,
    }

    if stype == CREDIT_CARD:
        # Card spending is recorded as expense, so a used card carries a NEGATIVE balance.
        # The tile shows what is owed, as a positive number under an "Outstanding" label.
        source['balance_label'] = 'Outstanding'
        source['outstanding'] = str(abs(balance).quantize(Decimal('0.01')) if balance < 0
                                    else Decimal('0.00'))
    elif stype == SPLITWISE:
        # The Splitwise account's balance is deliberately never mutated (so it can't
        # distort bank balances), which makes it meaningless as a tile figure. The real
        # position lives in Splitwise; the client fetches it from /api/splitwise/balance/.
        source['balance_label'] = 'Net balance'
        source['use_live_balance'] = True
    else:
        source['balance_label'] = 'Available balance'
    return source


def cash_source(user) -> dict:
    """
    The Cash tile. Always present — cash is manual, so an empty state is a prompt to add
    some, not a missing integration (spec §32).
    """
    cats = CashCategory.objects.filter(user=user, is_active=True)
    total = sum((Decimal(str(c.amount)) for c in cats), Decimal('0.00'))
    return {
        'source_id': 'cash',
        'source_type': CASH,
        'account_id': None,
        'institution': None,
        'display_name': 'Cash',
        'masked_identifier': None,
        'balance': str(total.quantize(Decimal('0.01'))),
        'balance_label': 'Manual balance',
        'currency': 'INR',
        'category_count': cats.count(),
        'last_updated': None,
    }


# Bank accounts, then credit cards, then Splitwise, then Cash (spec §31). Within a group
# the user's existing order is preserved by sorting on id, which is discovery order.
_GROUP_ORDER = {BANK_ACCOUNT: 0, CREDIT_CARD: 1, SPLITWISE: 2, CASH: 3}


def list_money_sources(user) -> list:
    accounts = (Account.objects
                .filter(user=user, is_active=True)
                .select_related('type')
                .order_by('id'))
    sources = [account_to_source(a) for a in accounts]
    sources.sort(key=lambda s: (_GROUP_ORDER.get(s['source_type'], 9), s['account_id'] or 0))
    sources.append(cash_source(user))
    return sources
