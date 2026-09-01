"""
Unit tests for the incoming Splitwise -> Traxen import mapping. These exercise the
pure transformation with a sample Splitwise expense payload (no live API / creds
needed), which is the core correctness-sensitive piece of the integration.
"""
from decimal import Decimal

from django.test import TestCase
from django.contrib.auth.models import User

from transaction.models import Transaction
from splitwise import services

# A sample /get_expenses entry: user 111 paid ₹1200, split equally with user 222.
SAMPLE = {
    'id': 999001,
    'description': 'Dinner at Toit',
    'cost': '1200.00',
    'date': '2026-08-10T19:30:00Z',
    'payment': False,
    'deleted_at': None,
    'users': [
        {'user': {'id': 111}, 'paid_share': '1200.00', 'owed_share': '600.00'},
        {'user': {'id': 222}, 'paid_share': '0.00', 'owed_share': '600.00'},
    ],
}


class SplitwiseImportTests(TestCase):
    def setUp(self):
        self.user, _ = User.objects.get_or_create(username='sw_import_user')

    def test_imports_owed_share_as_expense(self):
        # From user 222's perspective they owe ₹600.
        created = services._import_one_expense(self.user, 222, SAMPLE)
        self.assertTrue(created)
        txn = Transaction.objects.get(user=self.user, splitwise_expense_id=999001)
        self.assertEqual(txn.transaction_type, 'expense')
        self.assertEqual(txn.amount, Decimal('600.00'))
        self.assertTrue(txn.is_auto)
        self.assertEqual(txn.merchant_raw, 'Splitwise')

        # Booked to the dedicated Splitwise account (a payment source, not a bank),
        # and that account's balance is never mutated — so bank balances stay correct.
        self.assertIsNotNone(txn.account_id)
        self.assertEqual(txn.account.name, 'Splitwise')
        self.assertEqual(txn.account.current_balance, Decimal('0.00'))

    def test_import_reuses_one_splitwise_account(self):
        """Repeated imports must not spawn duplicate Splitwise accounts."""
        from account.models import Account
        services._import_one_expense(self.user, 222, SAMPLE)
        second = dict(SAMPLE, id=999002)
        services._import_one_expense(self.user, 222, second)
        self.assertEqual(
            Account.objects.filter(user=self.user, name='Splitwise').count(), 1)

    def test_import_categorises_from_description(self):
        """Imported expenses are categorised from the description, never left blank."""
        txn_created = services._import_one_expense(self.user, 222, dict(SAMPLE, id=999003,
                                                                        description='Dinner at Toit'))
        self.assertTrue(txn_created)
        txn = Transaction.objects.get(user=self.user, splitwise_expense_id=999003)
        self.assertIsNotNone(txn.category)
        self.assertEqual(txn.category.name, 'Food & Dining')

    def test_dedupes_same_expense(self):
        services._import_one_expense(self.user, 222, SAMPLE)
        again = services._import_one_expense(self.user, 222, SAMPLE)
        self.assertFalse(again)
        self.assertEqual(
            Transaction.objects.filter(user=self.user, splitwise_expense_id=999001).count(), 1)

    def test_skips_settle_up_payments(self):
        payment = dict(SAMPLE, id=999002, payment=True)
        self.assertFalse(services._import_one_expense(self.user, 222, payment))
        self.assertFalse(Transaction.objects.filter(splitwise_expense_id=999002).exists())

    def test_skips_deleted(self):
        deleted = dict(SAMPLE, id=999003, deleted_at='2026-08-10T20:00:00Z')
        self.assertFalse(services._import_one_expense(self.user, 222, deleted))

    def test_skips_when_user_not_in_expense(self):
        # user 333 is not a participant
        self.assertFalse(services._import_one_expense(self.user, 333, SAMPLE))

    def test_skips_when_user_paid(self):
        # From the payer's perspective (user 111 paid ₹1200, owes ₹600) — skip,
        # because their own payment is already in their bank feed.
        self.assertFalse(services._import_one_expense(self.user, 111, SAMPLE))
        self.assertFalse(Transaction.objects.filter(splitwise_expense_id=999001).exists())

    def test_skips_when_user_owes_nothing(self):
        # From the payer's perspective who owes 0 of their own portion.
        payer_only = dict(SAMPLE, id=999004, users=[
            {'user': {'id': 111}, 'paid_share': '1200.00', 'owed_share': '0.00'},
            {'user': {'id': 222}, 'paid_share': '0.00', 'owed_share': '1200.00'},
        ])
        self.assertFalse(services._import_one_expense(self.user, 111, payer_only))


class SplitwiseBuildUsersTests(TestCase):
    def test_payer_pays_full_cost_others_owe_shares(self):
        users, payer_owed = services._build_users(
            payer_id=111, cost=Decimal('1200.00'), participants=[
                {'user_id': 111, 'owed_share': '600.00'},
                {'user_id': 222, 'owed_share': '600.00'},
            ])
        # The payer's own share is returned so the caller can record what the transaction
        # actually cost this user, rather than what left their account.
        self.assertEqual(payer_owed, Decimal('600.00'))
        # payer entry first, pays full, owes their share
        self.assertEqual(users[0]['user_id'], 111)
        self.assertEqual(users[0]['paid_share'], '1200.00')
        self.assertEqual(users[0]['owed_share'], '600.00')
        # owed shares sum to cost; paid shares sum to cost
        self.assertEqual(sum(Decimal(u['owed_share']) for u in users), Decimal('1200.00'))
        self.assertEqual(sum(Decimal(u['paid_share']) for u in users), Decimal('1200.00'))
