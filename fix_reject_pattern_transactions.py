"""
Remove transactions created from SMS that the reject patterns now catch.

These are offers and statements, not money moving: EMI conversion invitations, loyalty
point credits, NPS unit allotments. Each was booked as a real transaction and moved the
account balance, so removing one has to put that balance back.

Re-runnable and safe: it only ever considers transactions whose SOURCE SMS is now rejected
by TransactionParser.is_rejected_pattern, so it can never touch a manual entry or a
transaction whose SMS still parses.

Dry run by default; pass --apply to write.
"""
import os
import sys
from decimal import Decimal

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings_prod')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402
from sms_parser.parser import TransactionParser  # noqa: E402
from transaction.models import Transaction  # noqa: E402

APPLY = '--apply' in sys.argv


def main():
    doomed = []
    for t in Transaction.objects.exclude(source_sms=None).select_related(
            'source_sms', 'account', 'category'):
        body = t.source_sms.message_body or ''
        if TransactionParser.is_rejected_pattern(body):
            doomed.append(t)

    if not doomed:
        print('No transactions came from an SMS the reject patterns now catch.')
        return

    print(f'{len(doomed)} phantom transaction(s):\n')
    per_account = {}
    for t in doomed:
        sign = '+' if t.transaction_type == 'income' else '-'
        print(f'  txn {t.id} | user {t.user_id} | {t.date:%Y-%m-%d} | '
              f'{sign}{t.amount} | {getattr(t.account, "name", None)}')
        print(f'      {" ".join((t.source_sms.message_body or "").split())[:110]}')
        if t.account_id:
            # Reverse what the original creation did to the balance.
            delta = Decimal(str(t.amount))
            per_account.setdefault(t.account_id, Decimal('0.00'))
            per_account[t.account_id] += (-delta if t.transaction_type == 'income' else delta)

    print('\nBalance corrections that would be applied:')
    for acct_id, delta in per_account.items():
        print(f'  account {acct_id}: {delta:+}')

    if not APPLY:
        print('\nDRY RUN — nothing written. Re-run with --apply.')
        return

    from account.models import Account
    with db_transaction.atomic():
        for t in doomed:
            t.delete()
        for acct_id, delta in per_account.items():
            a = Account.objects.select_for_update().get(id=acct_id)
            before = Decimal(str(a.current_balance or 0))
            a.current_balance = before + delta
            a.save(update_fields=['current_balance'])
            print(f'  account {acct_id}: {before} -> {a.current_balance}')
    print(f'\nDeleted {len(doomed)} transaction(s) and corrected {len(per_account)} balance(s).')


if __name__ == '__main__':
    main()
