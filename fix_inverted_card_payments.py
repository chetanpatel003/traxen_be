"""
Repair transactions where a credit-card BILL PAYMENT was booked as an expense.

"Payment of INR X has been received towards your ... Credit Card" is money arriving ON
the card. The parser's `payment of Rs.X` debit pattern claimed it before the credit
patterns were consulted, so the sign was inverted (fixed in sms_parser/parser.py).

Each affected row needs three corrections:
  1. transaction_type  expense -> income   (a payment ON the card clears outstanding)
  2. is_transfer = True — so no spending or income total counts it. The card's purchases
     were already counted when they happened; the payment that settles them must not be.
  3. account.current_balance  += 2 * amount  (it was subtracted; it should have been added)
  4. the category, which is an *expense* category on what is now an income row

Dry run by default:  python fix_inverted_card_payments.py
Apply:               python fix_inverted_card_payments.py --apply
"""
import os
import sys
import re
from decimal import Decimal

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings_prod')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402
from django.db.models import F  # noqa: E402

from account.models import Account  # noqa: E402
from transaction.models import Transaction, Category  # noqa: E402
from sms_parser.models import PendingTransaction  # noqa: E402

# The exact shape that was mis-signed. Deliberately narrow: it must match the message
# body, not just the account, so an unrelated card expense is never touched.
RECEIVED_RE = re.compile(
    r'payment\s+of\s+(?:rs\.?|inr|₹)?\s*[\d,.]+\s+(?:has\s+been\s+)?received',
    re.IGNORECASE)

APPLY = '--apply' in sys.argv


def income_category():
    """An income-side category to re-point these rows at, preferring an existing global
    one. Returns None rather than inventing a category if nothing suitable exists."""
    for name in ('Credit Card Payment', 'Transfer', 'Other Income', 'Income'):
        cat = Category.objects.filter(name__iexact=name, user__isnull=True).first()
        if cat:
            return cat
    return Category.objects.filter(is_expense=False, user__isnull=True).first()


def main():
    target = income_category()
    print(f"income category to use: {target.name if target else '<none found — leaving as is>'}")

    rows = (Transaction.objects
            .filter(transaction_type='expense', source_sms__isnull=False)
            .select_related('account', 'source_sms', 'category')
            .order_by('id'))

    affected = [t for t in rows if RECEIVED_RE.search(t.source_sms.message_body or '')]
    print(f"\naffected transactions: {len(affected)}\n")
    if not affected:
        return

    # Two transactions can share an account (both Axis *2449 here). Each Transaction
    # carries its OWN in-memory copy of that account, so saving them in turn would make
    # the second write clobber the first with a stale balance. Accumulate the deltas per
    # account and apply each account exactly once, with F() so the write is atomic.
    deltas = {}
    for t in affected:
        if t.account_id:
            deltas[t.account_id] = deltas.get(t.account_id, Decimal('0')) + 2 * t.amount

    for t in affected:
        acct = t.account
        print(f"[txn {t.id}] user={t.user_id} amount={t.amount} date={t.date:%Y-%m-%d}")
        print(f"    type      : expense -> income   (is_transfer -> True)")
        print(f"    category  : {t.category.name if t.category else None} -> "
              f"{target.name if target else '(unchanged)'}")
        print(f"    account   : {acct.name if acct else None}  (delta +{2 * t.amount})")
        print(f"    sms       : {t.source_sms.message_body[:100]}")

    print("\n=== account balance changes (all deltas combined) ===")
    accounts = {t.account_id: t.account for t in affected if t.account_id}
    for aid, delta in deltas.items():
        a = accounts[aid]
        print(f"  {a.name}: {a.current_balance} -> {a.current_balance + delta}  (+{delta})")

    if not APPLY:
        print("\nDRY RUN — nothing written. Re-run with --apply to commit.")
        return

    with db_transaction.atomic():
        for aid, delta in deltas.items():
            # Reverse the wrong subtraction AND apply the right addition.
            Account.objects.filter(pk=aid).update(current_balance=F('current_balance') + delta)

        for t in affected:
            t.transaction_type = 'income'
            t.is_transfer = True
            if target:
                t.category = target
            t.save(update_fields=['transaction_type', 'category', 'is_transfer'])

            updated = PendingTransaction.objects.filter(
                sms_message_id=t.source_sms_id, transaction_type='expense'
            ).update(transaction_type='income')
            if updated:
                print(f"[txn {t.id}] also corrected {updated} PendingTransaction row(s)")

    for aid in deltas:
        a = Account.objects.get(pk=aid)
        print(f"  {a.name} balance now {a.current_balance}")
    print(f"\nAPPLIED to {len(affected)} transaction(s).")


if __name__ == '__main__':
    main()
