"""
Every notification type the settings screen offers must actually send.

Five of the six toggles previously did nothing: only transaction and large-transaction
alerts had senders. These cover the four that were added, and the dedup that stops a
budget alert firing on every transaction of the day.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from account.goal_models import Goal
from account.models import Account, AccountType
from notifications import services
from notifications.models import NotificationLog, NotificationPreference
from transaction.models import Budget, Category, Transaction


class SenderTestBase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('notify', password='x')
        self.prefs, _ = NotificationPreference.objects.get_or_create(user=self.user)
        for f in ('enabled', 'budget_alerts', 'goal_alerts', 'daily_summary', 'weekly_summary'):
            setattr(self.prefs, f, True)
        self.prefs.quiet_hours_enabled = False
        self.prefs.save()
        at = AccountType.objects.create(name='Checking')
        self.account = Account.objects.create(user=self.user, type=at, name='HDFC *1111')
        self.food = Category.objects.create(name='Food & Dining', is_expense=True)

    def logs(self, ntype):
        return NotificationLog.objects.filter(user=self.user, type=ntype)

    def spend(self, amount, days_ago=0, category=None):
        return Transaction.objects.create(
            user=self.user, account=self.account, category=category or self.food,
            transaction_type='expense', amount=Decimal(str(amount)),
            date=timezone.now() - timedelta(days=days_ago), description='spend')


class BudgetAlertTest(SenderTestBase):
    def make_budget(self, amount='1000'):
        today = timezone.now().date()
        return Budget.objects.create(
            user=self.user, name='Food', amount=Decimal(amount),
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=25), is_active=True)

    def test_nothing_below_the_first_rung(self):
        budget = self.make_budget()
        with patch('transaction.budget_utils.compute_progress', return_value={
                'percentage_used': 10, 'total_spent': Decimal('100'),
                'amount': Decimal('1000'), 'days_left': 25}):
            services.notify_budget_alert(self.user, budget)
        self.assertEqual(self.logs('budget').count(), 0)

    def test_approaching_fires_once(self):
        budget = self.make_budget()
        with patch('transaction.budget_utils.compute_progress', return_value={
                'percentage_used': 85, 'total_spent': Decimal('850'),
                'amount': Decimal('1000'), 'days_left': 9}):
            services.notify_budget_alert(self.user, budget)
            services.notify_budget_alert(self.user, budget)   # same rung again
        self.assertEqual(self.logs('budget').count(), 1)
        log = self.logs('budget').first()
        self.assertIn('85%', log.title)
        self.assertIn('9 days', log.body)

    def test_exceeding_fires_even_after_approaching(self):
        budget = self.make_budget()
        with patch('transaction.budget_utils.compute_progress', return_value={
                'percentage_used': 85, 'total_spent': Decimal('850'),
                'amount': Decimal('1000'), 'days_left': 9}):
            services.notify_budget_alert(self.user, budget)
        with patch('transaction.budget_utils.compute_progress', return_value={
                'percentage_used': 120, 'total_spent': Decimal('1200'),
                'amount': Decimal('1000'), 'days_left': 4}):
            services.notify_budget_alert(self.user, budget)
        self.assertEqual(self.logs('budget').count(), 2)
        self.assertIn('over budget', self.logs('budget').first().title)

    def test_respects_the_toggle(self):
        budget = self.make_budget()
        self.prefs.budget_alerts = False
        self.prefs.save()
        with patch('transaction.budget_utils.compute_progress', return_value={
                'percentage_used': 120, 'total_spent': Decimal('1200'),
                'amount': Decimal('1000'), 'days_left': 4}):
            services.notify_budget_alert(self.user, budget)
        self.assertEqual(self.logs('budget').count(), 0)


class GoalMilestoneTest(SenderTestBase):
    def make_goal(self, saved, target='100000'):
        return Goal.objects.create(
            user=self.user, name='Trip', icon='✈️', target_amount=Decimal(target),
            current_amount=Decimal(str(saved)), timeline_months=12, status='active')

    def test_below_the_first_milestone_is_silent(self):
        self.make_goal(20000)  # 20%
        services.notify_goal_update(self.user)
        self.assertEqual(self.logs('goal').count(), 0)

    def test_milestone_fires_once_ever(self):
        self.make_goal(40000)  # 40% -> crosses 25
        services.notify_goal_update(self.user)
        services.notify_goal_update(self.user)
        self.assertEqual(self.logs('goal').count(), 1)
        self.assertIn('25%', self.logs('goal').first().title)

    def test_a_later_milestone_still_fires(self):
        goal = self.make_goal(40000)
        services.notify_goal_update(self.user)
        goal.current_amount = Decimal('60000')  # 60% -> crosses 50
        goal.save()
        services.notify_goal_update(self.user)
        self.assertEqual(self.logs('goal').count(), 2)
        self.assertIn('50%', self.logs('goal').first().title)

    def test_completion_reads_as_done(self):
        self.make_goal(100000)
        services.notify_goal_update(self.user)
        self.assertIn('done', self.logs('goal').first().title)


class SummaryTest(SenderTestBase):
    def test_daily_stays_silent_on_a_day_with_nothing(self):
        services.send_daily_summary(self.user)
        self.assertEqual(self.logs('summary').count(), 0)

    def test_daily_reports_the_day(self):
        self.spend(500)
        self.spend(300)
        services.send_daily_summary(self.user)
        log = self.logs('summary').first()
        self.assertIsNotNone(log)
        self.assertIn('800', log.title)
        self.assertIn('2 transactions', log.body)

    def test_weekly_compares_against_last_week(self):
        self.spend(1000, days_ago=0)
        services.send_weekly_summary(self.user)
        log = self.logs('summary').first()
        self.assertIsNotNone(log)
        self.assertIn('this week', log.title)

    def test_respects_the_toggle(self):
        self.spend(500)
        self.prefs.daily_summary = False
        self.prefs.save()
        services.send_daily_summary(self.user)
        self.assertEqual(self.logs('summary').count(), 0)


class QuietHoursTest(SenderTestBase):
    def test_quiet_hours_suppress_everything(self):
        # Built with timedelta rather than .replace(hour=...), which collapsed the window
        # to a single instant at either end of the day: at 23:47, min(23, hour + 1) capped
        # the end back onto `now`, so the microseconds it took to reach the check pushed
        # the clock past it and nothing was suppressed. Shifting a datetime wraps correctly
        # and always leaves a real two-hour window around now.
        now_dt = timezone.localtime()
        self.prefs.quiet_hours_enabled = True
        self.prefs.quiet_hours_start = (now_dt - timedelta(hours=1)).time()
        self.prefs.quiet_hours_end = (now_dt + timedelta(hours=1)).time()
        self.prefs.save()
        self.spend(500)
        Goal.objects.create(user=self.user, name='G', target_amount=Decimal('100'),
                            current_amount=Decimal('100'), timeline_months=1, status='active')
        services.send_daily_summary(self.user)
        services.notify_goal_update(self.user)
        self.assertEqual(NotificationLog.objects.filter(user=self.user).count(), 0)


class CurrencyTest(TestCase):
    def test_indian_grouping(self):
        for value, expected in [
            (640, '₹640'), (1800, '₹1,800'), (25000, '₹25,000'),
            (123456, '₹1,23,456'), (1250000, '₹12,50,000'), (10000000, '₹1,00,00,000'),
        ]:
            self.assertEqual(services._fmt(value), expected)
