"""
Repair: UPI purchases wrongly filed under the "Transfer" category.

The old parser keyword table mapped 'sent' and 'upi' to Transfer, so every HDFC UPI debit
("Sent Rs.394.80 From HDFC Bank A/C *5873 To Haldiram ... SMS BLOCK UPI ...") was
categorised Transfer. This re-derives the category only. It never touches balances,
amounts, dates or the is_transfer flag.

    python manage.py recategorize_upi_transfers                 # dry run (default)
    python manage.py recategorize_upi_transfers --apply [--user N]
    python manage.py recategorize_upi_transfers --apply --purge-global-transfer-maps
"""
import re
from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction

# HDFC-style UPI debit. Anchored on the three fixed labels in order: "Sent Rs.<amt>",
# "From <bank> A/C <masked>", "To <payee>". Whitespace/newlines are flexible.
UPI_SENT_RE = re.compile(
    r'\bSent\s+Rs\.?\s*[\d,]+(?:\.\d{1,2})?\s+From\s+.{1,60}?A/C\s*[*xX]*\d+\s+To\s+\S',
    re.IGNORECASE | re.DOTALL,
)


def mask(text, keep=4):
    text = (text or '').strip()
    return (text[:keep] + '…') if len(text) > keep else text


class Command(BaseCommand):
    help = 'Re-categorise UPI debits wrongly stored as Transfer (category only; dry run by default).'

    def add_arguments(self, parser):
        g = parser.add_mutually_exclusive_group()
        g.add_argument('--dry-run', action='store_true', help='Report only (default)')
        g.add_argument('--apply', action='store_true', help='Write the changes')
        parser.add_argument('--user', type=int, help='Limit to one user id')
        parser.add_argument('--purge-global-transfer-maps', action='store_true',
                            help='Also remove auto-learned (non user-defined) global merchant '
                                 'mappings / merchant defaults pointing at Transfer')

    def handle(self, *args, **opts):
        from analytics.services.transfers import TRANSFER_CATEGORY_NAMES
        from sms_parser.hybrid_parser import HybridSMSParser
        from sms_parser.transaction_creator import categorize_from_text, get_or_create_category
        from transaction.models import Category, Merchant, MerchantCategoryMap, Transaction

        apply = opts['apply']
        qs = (Transaction.objects
              .filter(transaction_type='expense', is_transfer=False,
                      category__name__in=TRANSFER_CATEGORY_NAMES, source_sms__isnull=False)
              .select_related('source_sms', 'category'))
        if opts.get('user'):
            qs = qs.filter(user_id=opts['user'])

        parser = HybridSMSParser(use_llm=False)
        per_user, per_cat, samples, plan = Counter(), Counter(), [], []
        skipped = Counter()

        for t in qs.iterator():
            if not UPI_SENT_RE.search(t.source_sms.message_body or ''):
                skipped['not_upi_sent'] += 1
                continue
            merchant = t.merchant_raw or ''
            # User corrections: an explicit user-defined mapping for this merchant.
            if merchant and MerchantCategoryMap.objects.filter(
                    user_id=t.user_id, merchant__name__iexact=merchant, is_user_defined=True).exists():
                skipped['user_mapping'] += 1
                continue
            # Genuine transfer vocabulary (udhar / transfer / ...) in what the user sees.
            hit = [categorize_from_text(x) for x in (t.description, merchant) if x]
            if any(c and c.name.lower() == 'transfer' for c in hit):
                skipped['transfer_keyword'] += 1
                continue

            parsed_cat = parser._categorize_transaction(
                {'description': t.description, 'merchant': merchant, 'type': 'expense'})
            new = get_or_create_category('expense', merchant or None, parsed_cat, t.user)
            if new.name.lower() == 'transfer':
                # An auto-learned Transfer mapping for this merchant (poisoned by the old
                # keywords). Fall back to keywords on the merchant, else the default.
                new = (categorize_from_text(merchant) if merchant else None)
                if not new or new.name.lower() == 'transfer':
                    new = Category.objects.get_or_create(
                        name='General Expense', is_expense=True,
                        defaults={'description': 'Auto-created category for expense', 'icon': '💰'})[0]
            plan.append((t.id, new.id))
            per_user[t.user_id] += 1
            per_cat[new.name] += 1
            if len(samples) < 10:
                samples.append((t.id, t.user_id, str(t.amount), mask(merchant), new.name))

        self.stdout.write(f"{'APPLY' if apply else 'DRY RUN'}: {len(plan)} transactions to re-categorise")
        self.stdout.write(f"skipped: {dict(skipped)}")
        self.stdout.write(f"per user: {dict(per_user)}")
        self.stdout.write(f"per new category: {dict(per_cat)}")
        for s in samples:
            self.stdout.write(f"  sample txn={s[0]} user={s[1]} amount={s[2]} merchant={s[3]} -> {s[4]}")

        stale_maps = MerchantCategoryMap.objects.filter(
            user__isnull=True, is_user_defined=False, category__name__in=TRANSFER_CATEGORY_NAMES)
        stale_merchants = Merchant.objects.filter(category__name__in=TRANSFER_CATEGORY_NAMES)
        self.stdout.write(f"auto-learned global Transfer mappings: {stale_maps.count()}, "
                          f"merchant defaults = Transfer: {stale_merchants.count()}")

        if not apply:
            self.stdout.write('Dry run only. Re-run with --apply to write.')
            return
        with db_transaction.atomic():
            for txn_id, cat_id in plan:
                # .update(): category column only; no save() side effects, no balances.
                Transaction.objects.filter(pk=txn_id).update(category_id=cat_id)
            if opts['purge_global_transfer_maps']:
                stale_maps.delete()
                stale_merchants.update(category=None)
        self.stdout.write(self.style.SUCCESS(f'Updated {len(plan)} transactions.'))
