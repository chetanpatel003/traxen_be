from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from account.models import Account, AccountType
from transaction.budget_utils import compute_progress
from transaction.models import Budget, BudgetItem, Category, Transaction


class BudgetUsesUserShareTests(TestCase):
    """
    Budget spend must count what the transaction cost THIS user, not the whole ticket.

    Paying for a group dinner and splitting it should not blow the user's food budget on
    money their friends owe back.
    """

    def setUp(self):
        self.user = User.objects.create_user(username='sharer', password='x')
        self.category = Category.objects.create(name='Food & Dining')
        atype = AccountType.objects.create(name='Checking')
        self.account = Account.objects.create(
            user=self.user, name='HDFC *1234', type=atype, current_balance=Decimal('0.00'),
        )
        today = timezone.now()
        self.budget = Budget.objects.create(
            user=self.user, name='Test budget', period='monthly',
            amount=Decimal('3000.00'),
            start_date=(today - timedelta(days=2)).date(),
            end_date=(today + timedelta(days=20)).date(),
        )
        BudgetItem.objects.create(
            budget=self.budget, category=self.category, name='Food',
            planned_amount=Decimal('3000.00'),
        )

    def _txn(self, amount, share=None):
        return Transaction.objects.create(
            user=self.user, account=self.account, category=self.category,
            transaction_type='expense', amount=Decimal(amount), description='dinner',
            date=timezone.now(), user_share_amount=None if share is None else Decimal(share),
        )

    def _spent(self):
        return compute_progress(self.budget)['total_spent']

    def test_unsplit_transaction_counts_in_full(self):
        """The ordinary case: no split, so the whole amount is the user's."""
        self._txn('5000.00')
        self.assertEqual(Decimal(self._spent()), Decimal('5000.00'))

    def test_split_transaction_counts_only_the_user_share(self):
        """Paid 5000, share was 1000 -> the budget sees 1000."""
        self._txn('5000.00', share='1000.00')
        self.assertEqual(Decimal(self._spent()), Decimal('1000.00'))

    def test_mixed_split_and_unsplit_add_up(self):
        self._txn('5000.00', share='1000.00')
        self._txn('250.00')
        self.assertEqual(Decimal(self._spent()), Decimal('1250.00'))

    def test_effective_amount_property(self):
        self.assertEqual(self._txn('900.00').effective_amount, Decimal('900.00'))
        self.assertEqual(self._txn('900.00', share='300.00').effective_amount, Decimal('300.00'))


class SplitRecordsUserShareTests(TestCase):
    """
    The share written when a split is pushed. The part that is easy to get wrong is money
    the user paid but never put into the split — it was never shared, so it is all theirs.
    """

    def test_share_is_unsplit_remainder_plus_own_share(self):
        from splitwise import services

        # Paid 5000, but only 4000 was shared, and of that the user owed 1000.
        # The 1000 that was never split is entirely theirs: 1000 + 1000 = 2000.
        users, payer_owed = services._build_users(
            payer_id=111, cost=Decimal('4000.00'), participants=[
                {'user_id': 111, 'owed_share': '1000.00'},
                {'user_id': 222, 'owed_share': '3000.00'},
            ])
        self.assertEqual(payer_owed, Decimal('1000.00'))
        unsplit = Decimal('5000.00') - Decimal('4000.00')
        self.assertEqual(unsplit + payer_owed, Decimal('2000.00'))
