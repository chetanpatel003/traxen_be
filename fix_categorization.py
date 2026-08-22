"""
One-off: undo the damage from fallback categories being learned as global facts.

Two passes:

1. Delete auto-learned GLOBAL merchant mappings that point at a placeholder category
   ("General Expense" / "Other Income"). Those encode "we could not tell" as though it
   were knowledge, and because a global mapping outranks the keyword table they stopped
   the merchant from ever being re-evaluated — cementing Zomato, Blinkit, PVR and
   Makemytrip as General Expense for every user.

2. Re-derive the category of transactions still sitting on a placeholder (or none).
   Only placeholders are touched, so no user's deliberate choice is overwritten and no
   information is lost — a row can only move from "unknown" to something specific.

Run with --apply to write; default is a dry run.
"""
import os
import sys
from collections import Counter

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402

from sms_parser.transaction_creator import (  # noqa: E402
    categorize_from_text, is_placeholder_category,
)
from transaction.models import MerchantCategoryMap, Transaction  # noqa: E402


def clean_poisoned_mappings(apply: bool) -> int:
    """Pass 1 — drop auto-learned global mappings that mean 'unknown'."""
    doomed = [
        m for m in MerchantCategoryMap.objects.select_related('merchant', 'category')
        .filter(user__isnull=True, is_user_defined=False)
        if m.category and is_placeholder_category(m.category)
    ]
    print(f'\n=== Pass 1: {len(doomed)} poisoned global mapping(s) ===')
    for m in doomed:
        name = m.merchant.name if m.merchant else '?'
        better = categorize_from_text(name)
        arrow = f' -> would now resolve to {better.name}' if better else ' -> still no keyword match'
        print(f'  drop {name!r:28} = {m.category.name}{arrow}')
    if apply and doomed:
        MerchantCategoryMap.objects.filter(id__in=[m.id for m in doomed]).delete()
    return len(doomed)


def recategorize_placeholders(apply: bool) -> Counter:
    """Pass 2 — improve transactions stuck on a placeholder category."""
    changes = Counter()
    rows = (Transaction.objects.select_related('category', 'merchant')
            .filter(transaction_type='expense'))
    updates = []
    for t in rows:
        if t.category and not is_placeholder_category(t.category):
            continue  # a real category — never overwrite
        parts = [t.description or '', t.merchant_raw or '',
                 t.merchant.display_name if t.merchant else '']
        text = ' '.join(p for p in parts if p)
        better = categorize_from_text(text)
        if better and better.id != t.category_id:
            updates.append((t, better))
            changes[f'{t.category.name if t.category else "None"} -> {better.name}'] += 1

    print(f'\n=== Pass 2: {len(updates)} transaction(s) can be improved ===')
    for label, count in changes.most_common():
        print(f'  {count:4}  {label}')
    print('\n  examples:')
    for t, better in updates[:15]:
        print(f'    #{t.id} {str(t.category):<16} -> {better.name:<18} {t.description[:34]!r}')

    if apply and updates:
        with db_transaction.atomic():
            for t, better in updates:
                t.category = better
                t.save(update_fields=['category', 'updated_at'])
    return changes


def main(apply: bool):
    dropped = clean_poisoned_mappings(apply)
    changes = recategorize_placeholders(apply)
    total = sum(changes.values())
    print(f'\n{"APPLIED" if apply else "DRY RUN"}: '
          f'{dropped} mapping(s), {total} transaction(s).')
    if not apply:
        print('Re-run with --apply to write.')


if __name__ == '__main__':
    main('--apply' in sys.argv)
