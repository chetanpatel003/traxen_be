"""
Repair the ledger after the PNB parser fixes.

1. UPI CREDITS that never parsed. "A/c X1596 credited for INR 3050.00 ... by NAME thru
   UPI" had no credit pattern, so the SMS was stored with "Could not parse transaction
   details" and the income never reached the ledger. Each is re-parsed and booked through
   create_transaction_from_sms — the one balance-mutation path — so the account balance
   moves exactly as it would have on arrival. Push notifications are suppressed: these
   are weeks-old credits, not news.

2. UPI DEBITS with a bogus payee. "debited INR X ... to NAME thru UPI:... Fwd this SMS to
   9264092640 to block UPI-PNB" named the payee "Block Upi" (from the footer). The payee
   is corrected; a description the user typed is kept, and the category is left alone
   (the user may have chosen it).

Scope: PNB senders only, rule-based parser only (no LLM), so it can't turn a promo into
a transaction. Re-runnable: booked credits are marked transaction_created and dedup by
sms_hash; fixed debits no longer match "Block Upi".

Dry run by default; pass --apply to write.
"""
import os
import sys

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings_prod')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402
import notifications.services as notif  # noqa: E402
from sms_parser.hybrid_parser import HybridSMSParser  # noqa: E402
from sms_parser.models import SMSMessage  # noqa: E402
from sms_parser.parser import TransactionParser  # noqa: E402
from sms_parser.transaction_creator import (  # noqa: E402
    create_transaction_from_sms, find_or_create_merchant_with_alias,
)
from transaction.models import Transaction  # noqa: E402

APPLY = '--apply' in sys.argv
PNB = 'PNBSMS'


def rebook_failed_credits(parser):
    qs = SMSMessage.objects.filter(
        sender__icontains=PNB,
        transaction_created=False,
        error_message='Could not parse transaction details',
    ).order_by('received_at')
    booked = 0
    for sms in qs:
        parsed = parser.parse(sms.sender, sms.message_body, user=sms.user)
        if not (parsed.get('parsed') and parsed.get('amount')):
            continue  # still not a transaction (e.g. "will be debited" reminders)
        print(f"  credit  sms={sms.id} user={sms.user_id} {parsed['type']} "
              f"₹{parsed['amount']} from {parsed.get('merchant')!r} "
              f"on {sms.received_at:%Y-%m-%d}")
        if APPLY:
            with db_transaction.atomic():
                txn = create_transaction_from_sms(sms.user, sms, parsed)
                if txn:
                    sms.transaction_created = True
                    sms.error_message = None
                    sms.save(update_fields=['transaction_created', 'error_message'])
                    booked += 1
        else:
            booked += 1
    return booked


def fix_block_upi_payees():
    fixed = 0
    qs = Transaction.objects.filter(
        merchant_raw__istartswith='block upi', source_sms__isnull=False,
        source_sms__sender__icontains=PNB,
    ).select_related('source_sms')
    for txn in qs:
        payee = TransactionParser.extract_thru_party(txn.source_sms.message_body)
        if not payee:
            continue
        keep_desc = (txn.description or '').strip().lower() not in ('', 'block upi')
        print(f"  payee   txn={txn.id} ₹{txn.amount} 'Block Upi' -> {payee!r}"
              f"{' (keeping description ' + repr(txn.description) + ')' if keep_desc else ''}")
        if APPLY:
            merchant = find_or_create_merchant_with_alias(payee, txn.category)
            txn.merchant = merchant
            txn.merchant_raw = payee
            if not keep_desc:
                txn.description = merchant.display_name if merchant else payee
            txn.save(update_fields=['merchant', 'merchant_raw', 'description'])
        fixed += 1
    return fixed


def main():
    # Old credits must not push "you received ₹X" today.
    notif.notify_transaction_created = lambda *a, **k: None
    notif.notify_budget_alert = lambda *a, **k: None

    parser = HybridSMSParser(use_llm=False)
    print('PNB UPI credits to book:')
    booked = rebook_failed_credits(parser)
    print('PNB debits with payee "Block Upi":')
    fixed = fix_block_upi_payees()
    print(f"\n{'Applied' if APPLY else 'DRY RUN'}: {booked} credits booked, {fixed} payees fixed")


if __name__ == '__main__':
    main()
