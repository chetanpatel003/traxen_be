"""
One-off: collapse duplicate SMS-derived transactions before the uniq_user_sms_hash
constraint is applied.

Duplicates exist because dedup was check-then-insert (a race) and because the hash used
to include the SMS timestamp, which the two capture paths report a second or two apart.
Keeps the OLDEST row of each (user, sms_hash) group, deletes the rest, and refunds the
double-counted amount to the account balance.

Run with --apply to actually write; default is a dry run.
"""
import os
import sys
from collections import defaultdict
from decimal import Decimal

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402

from transaction.models import Transaction  # noqa: E402


def main(apply: bool):
    groups = defaultdict(list)
    qs = Transaction.objects.exclude(sms_hash__isnull=True).exclude(sms_hash='')
    for t in qs.order_by('id'):
        groups[(t.user_id, t.sms_hash)].append(t)

    dupes = {k: v for k, v in groups.items() if len(v) > 1}
    if not dupes:
        print('No duplicate (user, sms_hash) groups found.')
        return

    balance_fix = defaultdict(Decimal)
    to_delete = []
    for (user_id, sms_hash), rows in sorted(dupes.items()):
        keep, drop = rows[0], rows[1:]
        print(f'user={user_id} hash={sms_hash[:12]}… keep #{keep.id} '
              f'({keep.transaction_type} {keep.amount} {keep.date:%Y-%m-%d %H:%M:%S}) '
              f'drop {[d.id for d in drop]}')
        for d in drop:
            to_delete.append(d)
            if d.account_id:
                # Undo the balance effect this phantom row applied.
                delta = Decimal(str(d.amount))
                balance_fix[d.account_id] += delta if d.transaction_type == 'expense' else -delta

    print(f'\n{len(dupes)} duplicate groups, {len(to_delete)} rows to delete.')
    for acct_id, delta in sorted(balance_fix.items()):
        print(f'  account {acct_id}: balance {delta:+} correction')

    if not apply:
        print('\nDRY RUN — re-run with --apply to write.')
        return

    from account.models import Account
    with db_transaction.atomic():
        Transaction.objects.filter(id__in=[t.id for t in to_delete]).delete()
        for acct_id, delta in balance_fix.items():
            acct = Account.objects.filter(id=acct_id).first()
            if acct:
                acct.current_balance = Decimal(str(acct.current_balance)) + delta
                acct.save(update_fields=['current_balance'])
    print('\nApplied.')


if __name__ == '__main__':
    main('--apply' in sys.argv)
