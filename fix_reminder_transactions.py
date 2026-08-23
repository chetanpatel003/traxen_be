"""
One-off: remove transactions created from SMS that were only reminders.

Bill-due notices, statement alerts and "will be debited" mandate warnings announce money
that has NOT moved. They were being parsed as spend — and because a card bill carries the
full outstanding amount, a single one could distort a balance by tens of thousands.

For every SMS that the (now stricter) reject patterns catch but which produced a
transaction, the transaction is removed and its effect on the account balance reversed.
Matching is by sms_hash so only the row that SMS created is touched.

Run with --apply to write; default is a dry run.
"""
import hashlib
import os
import sys
from collections import defaultdict
from decimal import Decimal

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402

from account.models import Account  # noqa: E402
from sms_parser.models import SMSMessage  # noqa: E402
from sms_parser.parser import TransactionParser  # noqa: E402
from sms_parser.transaction_creator import generate_sms_hash  # noqa: E402
from transaction.models import Transaction  # noqa: E402


def _legacy_hash(sender, body, received_at, amount):
    """The hash format used before the timestamp was dropped from the key.

    Rows created under the old scheme still carry it, so both formats have to be tried or
    only the most recent phantom would be found.
    """
    unique = f'{sender}|{body}|{received_at.isoformat()}|{amount}'
    return hashlib.sha256(unique.encode('utf-8')).hexdigest()


def candidates():
    """(SMSMessage, Transaction) pairs where a reminder produced a transaction."""
    pairs = []
    reminders = [s for s in SMSMessage.objects.filter(transaction_created=True)
                 if TransactionParser.is_rejected_pattern(s.message_body)]
    if not reminders:
        return pairs

    user_ids = {s.user_id for s in reminders}
    by_user = defaultdict(list)
    for txn in (Transaction.objects.filter(user_id__in=user_ids)
                .exclude(sms_hash=None).exclude(sms_hash='')):
        by_user[txn.user_id].append(txn)

    claimed = set()
    for sms in reminders:
        for txn in by_user.get(sms.user_id, []):
            if txn.id in claimed:
                continue
            current = generate_sms_hash(sms.sender, sms.message_body, sms.received_at, txn.amount)
            legacy = _legacy_hash(sms.sender, sms.message_body, sms.received_at, txn.amount)
            if txn.sms_hash in (current, legacy):
                pairs.append((sms, txn))
                claimed.add(txn.id)
                break
    return pairs


def main(apply: bool):
    pairs = candidates()
    if not pairs:
        print('No reminder-derived transactions found.')
        return

    balance_fix = defaultdict(Decimal)
    print(f'\n=== {len(pairs)} transaction(s) created from reminders ===')
    for sms, txn in pairs:
        body = sms.message_body.replace('\n', ' ')[:72]
        print(f'  user {txn.user_id}: txn #{txn.id} {txn.transaction_type:7} '
              f'{txn.amount:>12} — {body!r}')
        if txn.account_id:
            delta = Decimal(str(txn.amount))
            # Undo what this phantom applied to the balance.
            balance_fix[txn.account_id] += delta if txn.transaction_type == 'expense' else -delta

    print('\n  balance corrections:')
    for acct_id, delta in sorted(balance_fix.items()):
        acct = Account.objects.filter(id=acct_id).first()
        name = acct.name if acct else f'#{acct_id}'
        print(f'    {name:22} {delta:+}')

    if not apply:
        print('\nDRY RUN — re-run with --apply to write.')
        return

    with db_transaction.atomic():
        Transaction.objects.filter(id__in=[t.id for _, t in pairs]).delete()
        for acct_id, delta in balance_fix.items():
            acct = Account.objects.filter(id=acct_id).first()
            if acct:
                acct.current_balance = Decimal(str(acct.current_balance)) + delta
                acct.save(update_fields=['current_balance'])
        # These SMS no longer have a transaction behind them.
        SMSMessage.objects.filter(id__in=[s.id for s, _ in pairs]).update(
            transaction_created=False)
    print(f'\nAPPLIED: removed {len(pairs)} transaction(s).')


if __name__ == '__main__':
    main('--apply' in sys.argv)
