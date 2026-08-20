"""
Analytics v2 (rolling horizon) — resolver + engine tests (spec §9).

Resolver tests are pure with an injected `today`. Engine tests build a small ORM
fixture and call the assembling view directly (APIRequestFactory + force_authenticate,
so no MIDDLEWARE override is needed).
"""
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from analytics.services.periods import (
    resolve_trailing_window, resolve_forecast_horizon, redistribute_weights,
    normalize_selection, HORIZON_DAYS,
)
from analytics.views import cards

TODAY = timezone.make_aware(datetime(2026, 8, 20, 12, 0))


class PeriodResolverTest(TestCase):
    def test_normalize_aliases(self):
        self.assertEqual(normalize_selection('this_month'), 'thisMonth')
        self.assertEqual(normalize_selection('90d'), 'threeMonths')
        self.assertEqual(normalize_selection('Past 3 Months'), 'threeMonths')
        self.assertEqual(normalize_selection('all_time'), 'allTime')
        self.assertEqual(normalize_selection(None), 'thisMonth')

    def test_this_month_both_directions(self):
        t = resolve_trailing_window('thisMonth', TODAY)
        self.assertEqual(t['startDate'].date(), datetime(2026, 8, 1).date())
        self.assertEqual(t['endDate'], TODAY)
        self.assertTrue(t['isCurrent'])
        self.assertEqual(t['previousStartDate'].date(), datetime(2026, 7, 1).date())

        h = resolve_forecast_horizon('thisMonth', TODAY)
        self.assertEqual(h['startDate'], TODAY)          # forecast starts today
        self.assertEqual(h['endDate'].date(), datetime(2026, 8, 31).date())
        self.assertTrue(h['isForecastable'])
        self.assertEqual(h['velocityAnchor'].date(), datetime(2026, 8, 1).date())  # month-to-date velocity

    def test_three_months(self):
        t = resolve_trailing_window('threeMonths', TODAY)
        self.assertEqual(t['startDate'], TODAY - timedelta(days=90))
        self.assertEqual(t['endDate'], TODAY)
        h = resolve_forecast_horizon('threeMonths', TODAY)
        self.assertEqual(h['startDate'], TODAY)
        self.assertEqual(h['endDate'], TODAY + timedelta(days=90))
        self.assertEqual(h['daysElapsed'], 0)            # zero elapsed -> reweight

    def test_all_time_forward_is_one_year(self):
        h = resolve_forecast_horizon('allTime', TODAY)
        self.assertEqual(h['endDate'], TODAY + timedelta(days=HORIZON_DAYS['allTime']))
        self.assertTrue(h['isForecastable'])             # NOT an empty state
        t = resolve_trailing_window('allTime', TODAY, inception=TODAY - timedelta(days=400))
        self.assertIsNone(t['previousStartDate'])        # no comparison for all-history

    def test_specific_past_month_not_forecastable(self):
        july = datetime(2026, 7, 15).date()
        t = resolve_trailing_window('specificMonth', TODAY, month=july)
        self.assertFalse(t['isCurrent'])
        self.assertEqual(t['startDate'].date(), datetime(2026, 7, 1).date())
        self.assertEqual(t['endDate'].date(), datetime(2026, 7, 31).date())
        h = resolve_forecast_horizon('specificMonth', TODAY, month=july)
        self.assertFalse(h['isForecastable'])            # falls back to actual/reconstructed

    def test_custom_ranges(self):
        past_s, past_e = datetime(2026, 5, 1).date(), datetime(2026, 5, 31).date()
        h = resolve_forecast_horizon('customRange', TODAY, start_date=past_s, end_date=past_e)
        self.assertFalse(h['isForecastable'])            # fully past

        fut_s, fut_e = datetime(2026, 9, 1).date(), datetime(2026, 9, 30).date()
        h2 = resolve_forecast_horizon('customRange', TODAY, start_date=fut_s, end_date=fut_e)
        self.assertTrue(h2['isForecastable'])
        self.assertEqual(h2['daysElapsed'], 0)           # whole range in the future

        strad_s, strad_e = datetime(2026, 8, 10).date(), datetime(2026, 9, 10).date()
        h3 = resolve_forecast_horizon('customRange', TODAY, start_date=strad_s, end_date=strad_e)
        self.assertEqual(h3['startDate'], TODAY)         # forecast starts today, not range start

    def test_weight_reallocation(self):
        w = redistribute_weights(
            {'velocity': 0.5, 'historical': 0.3, 'committed': 0.2},
            {'velocity': False, 'historical': True, 'committed': True})
        self.assertAlmostEqual(w['velocity'], 0.0)
        self.assertAlmostEqual(w['historical'] + w['committed'], 1.0, places=6)  # scaled to full weight
        self.assertGreater(w['historical'], 0.3)


class CardsEngineTest(TestCase):
    def setUp(self):
        from account.models import Account
        from transaction.models import Category, Transaction, Budget, BudgetItem
        self.user = User.objects.create_user('cards_user', password='x')
        self.acct = Account.objects.create(user=self.user, name='HDFC',
                                           current_balance=Decimal('50000.00'))
        self.food = Category.objects.create(name='Food & Dining')
        # month-to-date spending
        for day, amt in [(3, '500'), (8, '700'), (14, '800')]:
            Transaction.objects.create(user=self.user, account=self.acct, category=self.food,
                                       transaction_type='expense', amount=Decimal(amt),
                                       date=timezone.make_aware(datetime(2026, 8, day, 12, 0)))
        Transaction.objects.create(user=self.user, account=self.acct, category=self.food,
                                   transaction_type='income', amount=Decimal('60000.00'),
                                   date=timezone.make_aware(datetime(2026, 8, 1, 9, 0)))
        b = Budget.objects.create(user=self.user, name='Aug', amount=Decimal('5000.00'),
                                  period='monthly', start_date=datetime(2026, 8, 1).date(),
                                  end_date=datetime(2026, 8, 31).date())
        BudgetItem.objects.create(budget=b, category=self.food, name='Food',
                                  planned_amount=Decimal('5000.00'))

    def _get(self, range_key):
        req = APIRequestFactory().get('/api/analytics/cards/', {'range': range_key})
        force_authenticate(req, user=self.user)
        resp = cards(req)
        resp.render()
        import json
        return resp.status_code, json.loads(resp.content)

    def test_all_four_cards_present_this_month(self):
        code, data = self._get('this_month')
        self.assertEqual(code, 200)
        for key in ('financialHealth', 'budgetPerformance', 'moneyForecast', 'safeToSpend'):
            self.assertIn(key, data)
        self.assertIn(data['trailingWindow']['type'], ('thisMonth',))
        self.assertEqual(data['forecastHorizon']['type'], 'thisMonth')
        # Budget Performance available (there IS a budget), and Food is tracked.
        self.assertTrue(data['budgetPerformance'].get('available'))
        # Money Forecast is a live projection for the current month.
        self.assertEqual(data['moneyForecast']['actualOrEstimated'], 'forecast')
        self.assertIsNotNone(data['moneyForecast']['confidence'])
        # Safe to Spend produces a status + total.
        self.assertIsNotNone(data['safeToSpend']['total'])

    def test_forward_reweights_on_rolling_horizon(self):
        code, data = self._get('3m')
        self.assertEqual(code, 200)
        # 3-month forward horizon starts today -> zero elapsed -> velocity weight redistributed.
        w = data['moneyForecast']['weightsUsed']
        self.assertAlmostEqual(w['velocity'], 0.0)
        self.assertAlmostEqual(w['historical'] + w['committed'], 1.0, places=2)

    def test_no_budget_empty_state(self):
        from transaction.models import Budget
        Budget.objects.filter(user=self.user).delete()
        code, data = self._get('this_month')
        self.assertEqual(code, 200)
        self.assertFalse(data['budgetPerformance'].get('available'))
        self.assertEqual(data['budgetPerformance'].get('emptyState'), 'No budget yet')
