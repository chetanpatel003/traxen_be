"""
Collapse private categories that duplicate a GLOBAL category of the same name.

Why these exist: CategoryViewSet.create used to mint a private category for whatever name
was typed, without checking whether one was already visible. A user typing 'Rent' — a name
the global set already has — got a second 'Rent' of their own. Transactions kept landing on
the global one (that is what the parser resolves to) while budget lines could point at the
private one, so a budget showed no spend against a category that obviously had some.

This repoints every reference from the private duplicate to the global original, then
deletes the now-unreferenced duplicate. It NEVER merges two globals, and never touches a
private category whose name has no global counterpart — those are genuinely the user's own.

Dry run by default; pass --apply to write.
"""
import os
import sys

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings_prod')
django.setup()

from django.db import transaction as db_transaction  # noqa: E402
from transaction.models import Category, Transaction, BudgetItem  # noqa: E402

APPLY = '--apply' in sys.argv

# Anything with a FK to Category has to be repointed, or the delete is blocked (PROTECT)
# or, worse, silently orphans the reference.
REFERRERS = (
    ('transactions', Transaction, 'category'),
    ('budget items', BudgetItem, 'category'),
)


def main():
    globals_by_name = {
        c.name.strip().lower(): c for c in Category.objects.filter(user__isnull=True)
    }
    dupes = []
    for c in Category.objects.filter(user__isnull=False).order_by('user_id', 'id'):
        g = globals_by_name.get(c.name.strip().lower())
        if g and g.id != c.id:
            dupes.append((c, g))

    if not dupes:
        print('No private categories duplicate a global name. Nothing to do.')
        return

    print(f'{len(dupes)} private duplicate(s) of a global category:\n')
    for private, glob in dupes:
        print(f"  '{private.name}' user={private.user_id}: private id={private.id} -> global id={glob.id}")
        for label, model, field in REFERRERS:
            n = model.objects.filter(**{field: private}).count()
            if n:
                print(f"      {n} {label} to repoint")
        print()

    if not APPLY:
        print('DRY RUN — nothing written. Re-run with --apply to make these changes.')
        return

    with db_transaction.atomic():
        for private, glob in dupes:
            for label, model, field in REFERRERS:
                moved = model.objects.filter(**{field: private}).update(**{field: glob})
                if moved:
                    print(f"  moved {moved} {label}: {private.id} -> {glob.id}")
            # Only ever deletes a duplicate we have just emptied.
            still = sum(m.objects.filter(**{f: private}).count() for _, m, f in REFERRERS)
            if still:
                raise RuntimeError(
                    f'category {private.id} still has {still} reference(s); refusing to delete'
                )
            private.delete()
            print(f"  deleted private '{private.name}' (id={private.id}, user={private.user_id})")
    print('\nDone.')


if __name__ == '__main__':
    main()
