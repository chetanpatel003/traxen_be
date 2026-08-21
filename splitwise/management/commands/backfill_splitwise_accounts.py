"""
Backfill: give every user with Splitwise-imported transactions a 'Splitwise'
account, and point those transactions at it.

Splitwise expenses used to be created with account=None, so they showed no payment
source. This provisions the account per user and attaches the existing rows.

Safety:
  * Only transactions with a splitwise_expense_id are touched.
  * Only rows whose account is NULL are reassigned — a transaction already booked
    to a real account is left alone and reported, never clobbered.
  * No balance is mutated (the Splitwise account stays at 0).

Usage:
    python manage.py backfill_splitwise_accounts --dry-run
    python manage.py backfill_splitwise_accounts
"""
from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction

from transaction.models import Transaction
from splitwise.services import get_or_create_splitwise_account, SPLITWISE_ACCOUNT_NAME


class Command(BaseCommand):
    help = "Create the Splitwise account per user and attach existing Splitwise transactions."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Report what would change without writing anything.')

    def handle(self, *args, **options):
        dry = options['dry_run']
        sw_txns = Transaction.objects.filter(splitwise_expense_id__isnull=False)
        user_ids = sorted(set(sw_txns.values_list('user_id', flat=True)))
        user_ids = [u for u in user_ids if u is not None]

        if not user_ids:
            self.stdout.write('No Splitwise transactions found — nothing to do.')
            return

        self.stdout.write(
            f"{'[DRY RUN] ' if dry else ''}{sw_txns.count()} Splitwise transaction(s) "
            f"across {len(user_ids)} user(s)."
        )

        created_accounts = 0
        attached = 0
        skipped_other_account = 0

        for uid in user_ids:
            rows = sw_txns.filter(user_id=uid)
            to_attach = rows.filter(account__isnull=True)
            other = rows.exclude(account__isnull=True).exclude(account__name=SPLITWISE_ACCOUNT_NAME)

            if dry:
                self.stdout.write(
                    f"  user {uid}: would attach {to_attach.count()} txn(s)"
                    + (f", leaving {other.count()} already on another account" if other.count() else '')
                )
                skipped_other_account += other.count()
                attached += to_attach.count()
                continue

            with db_transaction.atomic():
                from django.contrib.auth.models import User
                user = User.objects.get(pk=uid)
                before = user.accounts.filter(name=SPLITWISE_ACCOUNT_NAME).exists()
                account = get_or_create_splitwise_account(user)
                if not before:
                    created_accounts += 1
                n = to_attach.update(account=account)
                attached += n
                skipped_other_account += other.count()
                self.stdout.write(
                    f"  user {uid}: account #{account.id}"
                    f"{' (created)' if not before else ''} · attached {n} txn(s)"
                )

        self.stdout.write(self.style.SUCCESS(
            f"{'[DRY RUN] ' if dry else ''}Done — "
            f"{created_accounts} account(s) created, {attached} transaction(s) attached"
            + (f", {skipped_other_account} left on another account" if skipped_other_account else '')
        ))
