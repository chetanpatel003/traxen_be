"""
Weekly spending for the Home chart.

Built from the same transfer-clean scope as the rest of analytics, so the Home chart and
the Analytics page cannot disagree. The chart it feeds previously showed HARDCODED
figures (₹850, ₹1200, ...) that belonged to nobody.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from account.models import Account, AccountType
from analytics import views
from transaction.models import Category, Transaction


class WeeklySpendingTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('weekly', password='x')
        at = AccountType.objects.create(name='Checking')
        self.account = Account.objects.create(user=self.user, type=at, name='HDFC *1111')
        self.food = Category.objects.create(name='Food & Dining', is_expense=True)
        self.transfer = Category.objects.create(name='Transfer', is_expense=True)
        self.today = timezone.localtime().date()
        self.monday = self.today - timedelta(days=self.today.weekday())

    def spend(self, amount, on_date, category=None):
        when = timezone.make_aware(
            timezone.datetime.combine(on_date, timezone.datetime.min.time())
        ) + timedelta(hours=12)
        return Transaction.objects.create(
            user=self.user, account=self.account, category=category or self.food,
            transaction_type='expense', amount=Decimal(str(amount)),
            date=when, description='spend')

    def get(self):
        request = self.factory.get('/api/analytics/weekly-spending/')
        force_authenticate(request, user=self.user)
        return views.weekly_spending(request)

    def test_returns_seven_days_starting_monday(self):
        data = self.get().data
        self.assertEqual(len(data['days']), 7)
        self.assertEqual([d['day'] for d in data['days']],
                         ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
        self.assertEqual(data['week_start'], self.monday.isoformat())

    def test_totals_land_on_the_right_day(self):
        self.spend(500, self.monday)
        self.spend(300, self.monday)
        data = self.get().data
        by_day = {d['day']: d['amount'] for d in data['days']}
        self.assertEqual(by_day['Mon'], '800.00')

    def test_future_days_are_flagged_not_zeroed(self):
        """A day that has not happened is not a day of zero spending."""
        data = self.get().data
        for d in data['days']:
            expected = d['date'] > self.today.isoformat()
            self.assertEqual(d['future'], expected, d)

    def test_today_is_marked(self):
        data = self.get().data
        marked = [d for d in data['days'] if d['today']]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0]['date'], self.today.isoformat())

    def test_transfer_category_counts_as_spend(self):
        """Spent = money paid out (2026-11-16); only is_transfer rows / own-account pairs drop out."""
        self.spend(1000, self.monday)
        self.spend(5000, self.monday, category=self.transfer)
        by_day = {d['day']: d['amount'] for d in self.get().data['days']}
        self.assertEqual(by_day['Mon'], '6000.00')

    def test_average_uses_only_elapsed_days(self):
        """Dividing by 7 mid-week would understate the daily rate."""
        self.spend(700, self.monday)
        data = self.get().data
        elapsed = sum(1 for d in data['days'] if not d['future'])
        self.assertEqual(Decimal(data['average']),
                         (Decimal('700') / elapsed).quantize(Decimal('0.01')))

    def test_an_empty_week_is_zero_not_an_error(self):
        data = self.get().data
        self.assertEqual(data['total'], '0.00')
        self.assertEqual(len(data['days']), 7)

    def test_other_users_spending_is_not_included(self):
        stranger = User.objects.create_user('stranger9', password='x')
        at = AccountType.objects.get(name='Checking')
        acct = Account.objects.create(user=stranger, type=at, name='X *9999')
        Transaction.objects.create(
            user=stranger, account=acct, category=self.food, transaction_type='expense',
            amount=Decimal('9999'), date=timezone.now(), description='theirs')
        self.assertEqual(self.get().data['total'], '0.00')
