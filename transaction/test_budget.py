"""
Budget feature — derived progress + nested-create tests.

Uses the ORM + serializer directly (with an APIRequestFactory-built context) so the
suite doesn't need the API-client MIDDLEWARE override.
"""
from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from transaction.models import Budget, BudgetItem, Category, Transaction
from transaction.budget_utils import compute_progress, default_end_date
from api.serializers import BudgetSerializer

AUG_20 = timezone.make_aware(datetime(2026, 8, 20, 12, 0))


class BudgetProgressTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('bob', password='x')
        self.rent = Category.objects.create(name='Rent')
        self.groc = Category.objects.create(name='Groceries')
        self.budget = Budget.objects.create(
            user=self.user, name='August', amount=Decimal('25000.00'),
            period='monthly', start_date=date(2026, 8, 1), end_date=date(2026, 8, 31),
        )
        self.rent_item = BudgetItem.objects.create(
            budget=self.budget, category=self.rent, name='Rent',
            planned_amount=Decimal('20000.00'), sort_order=0)
        self.groc_item = BudgetItem.objects.create(
            budget=self.budget, category=self.groc, name='Groceries',
            planned_amount=Decimal('5000.00'), sort_order=1)

    def _expense(self, category, amount, day):
        return Transaction.objects.create(
            user=self.user, category=category, transaction_type='expense',
            amount=Decimal(amount),
            date=timezone.make_aware(datetime(2026, 8, day, 12, 0)),
        )

    def test_derived_spend_and_remaining(self):
        self._expense(self.rent, '20000.00', 1)
        self._expense(self.groc, '3250.00', 5)
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['total_spent'], Decimal('23250.00'))
        self.assertEqual(p['remaining'], Decimal('1750.00'))
        self.assertEqual(p['items_by_id'][self.groc_item.id]['spent'], Decimal('3250.00'))
        self.assertEqual(p['items_by_id'][self.groc_item.id]['percentage_used'], 65.0)
        self.assertEqual(p['items_by_id'][self.rent_item.id]['status'], 'at_risk')  # 100% used

    def test_on_track_status(self):
        self._expense(self.rent, '10000.00', 2)
        self._expense(self.groc, '3250.00', 5)   # 13250/25000 = 53%
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['status'], 'on_track')
        self.assertEqual(p['percentage_used'], 53.0)

    def test_over_budget(self):
        self._expense(self.rent, '20000.00', 1)
        self._expense(self.groc, '6000.00', 5)   # groc over its 5000
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['status'], 'over_budget')
        self.assertEqual(p['over_amount'], Decimal('1000.00'))
        self.assertEqual(p['remaining'], Decimal('-1000.00'))
        self.assertEqual(p['items_by_id'][self.groc_item.id]['status'], 'over_budget')
        self.assertEqual(p['items_by_id'][self.groc_item.id]['over_amount'], Decimal('1000.00'))

    def test_zero_spend_inside_period_is_on_track(self):
        # Spending nothing while the period runs is On Track, not "Not Started"
        # ("Not Started" is reserved for a period that hasn't begun — spec §4).
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['status'], 'on_track')
        self.assertEqual(p['total_spent'], Decimal('0.00'))
        self.assertEqual(p['percentage_used'], 0.0)

    def test_future_budget_not_started_never_negative_days(self):
        future = Budget.objects.create(
            user=self.user, name='October', amount=Decimal('40000.00'), period='monthly',
            start_date=date(2026, 10, 1), end_date=date(2026, 10, 31))
        BudgetItem.objects.create(budget=future, category=self.rent, name='Rent',
                                  planned_amount=Decimal('40000.00'))
        p = compute_progress(future, now=AUG_20)          # 42 days before it starts
        self.assertEqual(p['status'], 'not_started')
        self.assertEqual(p['days_until_start'], 42)
        self.assertTrue(p['is_future'])
        self.assertGreaterEqual(p['days_left'], 0)        # never negative
        self.assertEqual(p['time_label'], 'Starts in 42 days')

    def test_completed_budget(self):
        past = Budget.objects.create(
            user=self.user, name='July', amount=Decimal('10000.00'), period='monthly',
            start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))
        BudgetItem.objects.create(budget=past, category=self.groc, name='Groceries',
                                  planned_amount=Decimal('10000.00'))
        Transaction.objects.create(
            user=self.user, category=self.groc, transaction_type='expense',
            amount=Decimal('9000.00'), date=timezone.make_aware(datetime(2026, 7, 10, 12, 0)))
        p = compute_progress(past, now=AUG_20)
        self.assertEqual(p['status'], 'completed')
        self.assertTrue(p['is_completed'])
        self.assertEqual(p['days_left'], 0)
        self.assertEqual(p['time_label'], 'Completed')

    def test_at_risk_when_spending_outpaces_the_clock(self):
        # 80% of a monthly budget spent by day 5 -> pace ratio far above 1.15
        self._expense(self.rent, '20000.00', 2)
        p = compute_progress(self.budget, now=timezone.make_aware(datetime(2026, 8, 5, 12, 0)))
        self.assertEqual(p['status'], 'at_risk')

    def test_transfers_and_refunds_excluded(self):
        self._expense(self.groc, '1000.00', 5)
        # a transfer and a refund in the same category must NOT count as spend
        Transaction.objects.create(
            user=self.user, category=self.groc, transaction_type='expense',
            amount=Decimal('999.00'), is_transfer=True,
            date=timezone.make_aware(datetime(2026, 8, 6, 12, 0)))
        Transaction.objects.create(
            user=self.user, category=self.groc, transaction_type='expense',
            amount=Decimal('888.00'), is_refund=True,
            date=timezone.make_aware(datetime(2026, 8, 7, 12, 0)))
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['items_by_id'][self.groc_item.id]['spent'], Decimal('1000.00'))

    def test_out_of_period_expense_ignored(self):
        self._expense(self.groc, '4000.00', 5)               # in period
        Transaction.objects.create(                          # September — out of range
            user=self.user, category=self.groc, transaction_type='expense',
            amount=Decimal('9999.00'),
            date=timezone.make_aware(datetime(2026, 9, 3, 12, 0)))
        p = compute_progress(self.budget, now=AUG_20)
        self.assertEqual(p['items_by_id'][self.groc_item.id]['spent'], Decimal('4000.00'))

    def test_multiple_allocations_same_category_no_double_count(self):
        # Two EMI allocations sharing one category (e.g. personal loan + car loan)
        emi = Category.objects.create(name='EMI')
        b = Budget.objects.create(
            user=self.user, name='EMIs', amount=Decimal('20500.00'),
            period='monthly', start_date=date(2026, 8, 1), end_date=date(2026, 8, 31))
        i1 = BudgetItem.objects.create(budget=b, category=emi, name='Personal loan',
                                       planned_amount=Decimal('12000.00'), sort_order=0)
        i2 = BudgetItem.objects.create(budget=b, category=emi, name='Car loan',
                                       planned_amount=Decimal('8500.00'), sort_order=1)
        # one 5000 EMI expense — must be counted ONCE, not once per allocation
        Transaction.objects.create(
            user=self.user, category=emi, transaction_type='expense',
            amount=Decimal('5000.00'), date=timezone.make_aware(datetime(2026, 8, 3, 12, 0)))
        p = compute_progress(b, now=AUG_20)
        self.assertEqual(p['total_spent'], Decimal('5000.00'))          # not 10000
        self.assertEqual(p['total_planned'], Decimal('20500.00'))
        # category rollup aggregates both allocations, spend once
        self.assertEqual(p['by_category'][emi.id]['allocated'], Decimal('20500.00'))
        self.assertEqual(p['by_category'][emi.id]['spent'], Decimal('5000.00'))
        # per-item spend distributed proportionally, summing back to the category spend
        s1 = p['items_by_id'][i1.id]['spent']
        s2 = p['items_by_id'][i2.id]['spent']
        self.assertEqual(s1 + s2, Decimal('5000.00'))

    def test_zero_planned_no_division_error(self):
        empty = Budget.objects.create(
            user=self.user, name='Empty', amount=Decimal('0.00'),
            period='monthly', start_date=date(2026, 8, 1), end_date=date(2026, 8, 31))
        BudgetItem.objects.create(budget=empty, category=self.rent, name='Rent',
                                  planned_amount=Decimal('0.00'))
        p = compute_progress(empty, now=AUG_20)
        self.assertEqual(p['percentage_used'], 0.0)
        self.assertEqual(p['status'], 'not_started')


class BudgetSerializerCreateTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('alice', password='x')
        self.rent = Category.objects.create(name='Rent')
        self.groc = Category.objects.create(name='Groceries')
        self.factory = APIRequestFactory()

    def _ctx(self):
        req = self.factory.post('/api/budgets/')
        req.user = self.user
        return {'request': req}

    def test_nested_create_syncs_total_and_end_date(self):
        data = {
            'name': 'September Monthly Budget',
            'period': 'monthly',
            'start_date': '2026-09-01',
            'items': [
                {'category_id': self.rent.id, 'name': 'Rent', 'planned_amount': '20000.00'},
                {'category_id': self.groc.id, 'name': 'Groceries', 'planned_amount': '5000.00'},
            ],
        }
        s = BudgetSerializer(data=data, context=self._ctx())
        s.is_valid(raise_exception=True)
        budget = s.save()
        self.assertEqual(budget.amount, Decimal('25000.00'))        # summed from items
        self.assertEqual(budget.items.count(), 2)
        self.assertEqual(budget.end_date, date(2026, 9, 30))        # monthly default end
        self.assertEqual(budget.user, self.user)

    def test_weekly_default_end_date(self):
        self.assertEqual(default_end_date('weekly', date(2026, 8, 18)), date(2026, 8, 24))

    def test_reject_zero_amount_item(self):
        data = {
            'name': 'Bad', 'period': 'monthly', 'start_date': '2026-09-01',
            'items': [{'category_id': self.rent.id, 'name': 'Rent', 'planned_amount': '0'}],
        }
        s = BudgetSerializer(data=data, context=self._ctx())
        self.assertFalse(s.is_valid())

    def test_representation_has_derived_fields(self):
        data = {
            'name': 'Oct', 'period': 'monthly', 'start_date': '2026-10-01',
            'items': [{'category_id': self.groc.id, 'name': 'Groceries', 'planned_amount': '5000.00'}],
        }
        s = BudgetSerializer(data=data, context=self._ctx())
        s.is_valid(raise_exception=True)
        budget = s.save()
        rep = BudgetSerializer(budget, context=self._ctx()).data
        for key in ('total_planned', 'total_spent', 'remaining', 'percentage_used',
                    'status', 'status_label', 'days_left', 'days_total'):
            self.assertIn(key, rep)
        self.assertIn('spent', rep['items'][0])
