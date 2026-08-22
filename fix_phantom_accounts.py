"""
One-off: remove accounts that were invented from SMS sender headers.

Two kinds of damage, both from reading the raw "XX-SENDERID-Y" header:

1. One bank split across operators — VM-IDFCFB / AX-IDFCFB / JX-IDFCFB / VD-IDFCFB all
   describe the SAME IDFC account, but each produced its own. Same user + same last-4
   digits means the same account, so they are merged into the oldest.
2. Accounts named after a telecom, a depository or a broker, because the header was read
   as a bank name. These are removed and their transactions re-attributed to the account
   whose last-4 digits the SMS actually named.

Nothing is deleted while it still holds transactions. Run with --apply to write.
"""
import os
import re
import sys
from collections import defaultdict

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402

from account.account_discovery import AccountDiscovery  # noqa: E402
from account.models import Account  # noqa: E402
from transaction.models import Transaction  # noqa: E402

# "HDFC *6944" -> ("HDFC", "6944")
NAME_RE = re.compile(r'^\s*(?P<label>.*?)\s*[*xX]+\s*(?P<digits>\d{3,6})\s*$')


def parse(name):
    m = NAME_RE.match(name or '')
    return (m.group('label').strip(), m.group('digits')[-4:]) if m else ((name or '').strip(), None)


def looks_like_operator_header(label):
    """
    A name that came from the SMS header rather than a bank.

    Two shapes: the operator prefix glued to a fragment ("Vm-Idf", "Jx-Gro"), and a
    truncated non-bank sender ("Lyca M" from LYCAMB, a telecom).
    """
    label = (label or '').strip()
    if re.match(r'^[A-Za-z]{2}[-\s][A-Za-z]{1,4}$', label):
        return True
    core = re.sub(r'[^A-Za-z]', '', label).upper()
    return bool(core) and any(
        core.startswith(s[:4]) or s.startswith(core)
        for s in AccountDiscovery.NON_BANK_SENDERS if len(core) >= 3
    )


def is_known_bank(label):
    core = (label or '').replace(' ', '').upper()
    for bank, patterns in AccountDiscovery.BANK_PATTERNS.items():
        if core == bank.replace(' ', '').upper() or any(p in core for p in patterns):
            return True
    return False


def main(apply: bool):
    moves = []      # (from_account, to_account, txn_count, why)
    deletes = []    # (account, why)

    for user_id in Account.objects.values_list('user_id', flat=True).distinct():
        accounts = list(Account.objects.filter(user_id=user_id, is_active=True).order_by('id'))
        by_digits = defaultdict(list)
        for a in accounts:
            label, digits = parse(a.name)
            if digits:
                by_digits[digits].append((a, label))

        for digits, group in by_digits.items():
            if len(group) < 2:
                continue
            # Prefer a properly-named bank account as the survivor; else the oldest.
            preferred = [a for a, label in group if is_known_bank(label)]
            keep = preferred[0] if preferred else group[0][0]
            for a, label in group:
                if a.id == keep.id:
                    continue
                if looks_like_operator_header(label) or not is_known_bank(label):
                    n = Transaction.objects.filter(account=a).count()
                    moves.append((a, keep, n, f'same last-4 ({digits}) as {keep.name}'))

    moved_ids = {a.id for a, _, _, _ in moves}
    for a in Account.objects.filter(is_active=True).order_by('user_id', 'id'):
        if a.id in moved_ids:
            continue
        label, digits = parse(a.name)
        if not label or is_known_bank(label):
            continue
        if looks_like_operator_header(label):
            n = Transaction.objects.filter(account=a).count()
            if n == 0:
                deletes.append((a, 'named after an SMS operator header, no transactions'))

    print(f'\n=== Merge {len(moves)} duplicate account(s) ===')
    for a, keep, n, why in moves:
        print(f'  user {a.user_id}: {a.name!r:22} -> {keep.name!r:20} ({n} txn) — {why}')
    print(f'\n=== Delete {len(deletes)} phantom account(s) ===')
    for a, why in deletes:
        print(f'  user {a.user_id}: {a.name!r:22} — {why}')

    if not apply:
        print('\nDRY RUN — re-run with --apply to write.')
        return

    with db_transaction.atomic():
        for a, keep, _, _ in moves:
            Transaction.objects.filter(account=a).update(account=keep)
            a.delete()
        for a, _ in deletes:
            if Transaction.objects.filter(account=a).exists():
                continue  # gained transactions since the dry run — leave it alone
            a.delete()
    print(f'\nAPPLIED: merged {len(moves)}, deleted {len(deletes)}.')


if __name__ == '__main__':
    main('--apply' in sys.argv)
