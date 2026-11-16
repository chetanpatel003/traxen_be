"""
Movement and saving are not spending.

The heuristic only pairs an expense with a matching income in another of the user's OWN
accounts, so money that genuinely leaves — sent to a person, lent out — was counted as
spending and distorted every derived figure (a real account showed ₹284k "spent" when
actual consumption was ~₹45k).
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from account.models import Account, AccountType
from analytics.services.transfers import AnalyticsScope
from transaction.models import Category, Transaction


class TransferExclusionTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('scoped', password='x')
        at = AccountType.objects.create(name='Checking')
        self.a1 = Account.objects.create(user=self.user, type=at, name='HDFC *1111')
        self.a2 = Account.objects.create(user=self.user, type=at, name='SBI *2222')
        self.transfer = Category.objects.create(name='Transfer', is_expense=True)
        self.investment = Category.objects.create(name='Investment', is_expense=True)
        self.food = Category.objects.create(name='Food & Dining', is_expense=True)
        self.now = timezone.now()
        self.start = self.now - timedelta(days=30)
        self.end = self.now + timedelta(days=1)

    def txn(self, amount, ttype='expense', category=None, account=None, days_ago=1, **extra):
        return Transaction.objects.create(
            user=self.user, account=account or self.a1, category=category,
            transaction_type=ttype, amount=Decimal(str(amount)),
            date=self.now - timedelta(days=days_ago), description='t', **extra)

    def scope(self):
        return AnalyticsScope(self.user, self.start, self.end)

    def test_money_sent_to_a_person_is_spending(self):
        """Decision 2026-11-16: spent = money paid out. A Transfer CATEGORY no longer hides it
        (the parser had filed ordinary UPI purchases there)."""
        self.txn(1000, category=self.food)
        self.txn(25000, category=self.transfer)   # "Vinod mistri"
        self.assertEqual(self.scope().expense_total(), Decimal('26000'))

    def test_flagged_transfer_is_still_excluded(self):
        self.txn(1000, category=self.food)
        self.txn(25000, category=self.transfer, is_transfer=True)
        self.assertEqual(self.scope().expense_total(), Decimal('1000'))

    def test_transfer_category_income_counts_as_income(self):
        self.txn(5000, ttype='income', category=self.transfer)
        self.txn(20000, ttype='income', category=None)
        self.assertEqual(self.scope().income_total(), Decimal('25000'))

    def test_investing_is_not_spending(self):
        """An FD purchase must not make the savings rate look worse."""
        self.txn(1000, category=self.food)
        self.txn(15000, category=self.investment)
        s = self.scope()
        self.assertEqual(s.expense_total(), Decimal('1000'))
        self.assertEqual(s.savings_total(), Decimal('15000'))

    def test_ordinary_spending_is_untouched(self):
        self.txn(300, category=self.food)
        self.txn(700, category=self.food)
        self.assertEqual(self.scope().expense_total(), Decimal('1000'))

    def test_the_internal_transfer_heuristic_still_works(self):
        """An uncategorised move between two own accounts is still detected."""
        self.txn(5000, ttype='expense', account=self.a1, days_ago=2)
        self.txn(5000, ttype='income', account=self.a2, days_ago=2)
        s = self.scope()
        self.assertEqual(s.expense_total(), Decimal('0'))
        self.assertEqual(s.income_total(), Decimal('0'))

    def test_refunds_still_net_against_expense(self):
        self.txn(1000, category=self.food)
        Transaction.objects.create(
            user=self.user, account=self.a1, category=self.food,
            transaction_type='income', amount=Decimal('200'), is_refund=True,
            date=self.now - timedelta(days=1), description='refund')
        s = self.scope()
        self.assertEqual(s.expense_total(), Decimal('800'))
        self.assertEqual(s.income_total(), Decimal('0'))  # a refund is never income
