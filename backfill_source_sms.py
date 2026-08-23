"""
One-off: link existing transactions back to the SMS they were parsed from.

`Transaction.source_sms` is set at creation from now on, but older rows only carry
`sms_hash` — and that cannot be recomputed from a saved transaction, because the parser
hashed the amount BEFORE the database rounded it (Decimal('405') vs Decimal('405.00')
stringify differently and therefore hash differently).

So each candidate SMS is re-parsed to recover the amount the parser actually used, and the
hash rebuilt from that. Both the current and the legacy timestamped formats are tried.

Run with --apply to write; default is a dry run.
"""
import hashlib
import os
import sys
from collections import defaultdict
from datetime import timedelta

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from sms_parser.hybrid_parser import get_hybrid_parser  # noqa: E402
from sms_parser.models import SMSMessage  # noqa: E402
from sms_parser.transaction_creator import generate_sms_hash  # noqa: E402
from transaction.models import Transaction  # noqa: E402


def legacy_hash(sender, body, received_at, amount):
    return hashlib.sha256(
        f'{sender}|{body}|{received_at.isoformat()}|{amount}'.encode('utf-8')
    ).hexdigest()


def main(apply: bool):
    unlinked = list(Transaction.objects
                    .filter(source_sms__isnull=True)
                    .exclude(sms_hash__isnull=True).exclude(sms_hash=''))
    if not unlinked:
        print('Nothing to link.')
        return

    print(f'{len(unlinked)} transaction(s) carry a hash but no link.')
    parser = get_hybrid_parser(use_llm=False)

    # Index each SMS by the hashes it can produce, using the amount the PARSER returns.
    by_hash = {}
    sms_rows = SMSMessage.objects.filter(
        user_id__in={t.user_id for t in unlinked}).order_by('id')
    for sms in sms_rows:
        try:
            parsed = parser.parse(sms.sender, sms.message_body)
        except Exception:
            continue
        amount = (parsed or {}).get('amount')
        if amount is None:
            continue
        for h in (generate_sms_hash(sms.sender, sms.message_body, sms.received_at, amount),
                  legacy_hash(sms.sender, sms.message_body, sms.received_at, amount)):
            by_hash.setdefault(h, sms.id)

    matched, per_user = [], defaultdict(int)
    for txn in unlinked:
        sms_id = by_hash.get(txn.sms_hash)
        if sms_id:
            matched.append((txn, sms_id))
            per_user[txn.user_id] += 1

    print(f'\nMatched {len(matched)} of {len(unlinked)}.')
    for uid, n in sorted(per_user.items()):
        print(f'  user {uid}: {n}')
    for txn, sms_id in matched[:8]:
        print(f'  txn #{txn.id} ({txn.amount}) -> sms #{sms_id}')

    if not apply:
        print('\nDRY RUN — re-run with --apply to write.')
        return

    for txn, sms_id in matched:
        Transaction.objects.filter(id=txn.id).update(source_sms_id=sms_id)
    print(f'\nAPPLIED: linked {len(matched)}.')


if __name__ == '__main__':
    main('--apply' in sys.argv)
