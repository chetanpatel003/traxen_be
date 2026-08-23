"""
Last Month and This Year must resolve to their own windows.

Both previously fell through the alias map to `thisMonth`, so the Analytics period
selector silently showed this month's figures under another label — the exact
"never silently mix incompatible periods" failure the spec warns about.
"""
from datetime import datetime

from django.test import TestCase
from django.utils import timezone

from analytics.services import periods


class NewPeriodsTest(TestCase):
    def setUp(self):
        self.today = timezone.make_aware(datetime(2026, 8, 23, 12, 0))

    def test_aliases_no_longer_collapse_to_this_month(self):
        self.assertEqual(periods.normalize_selection('last_month'), 'lastMonth')
        self.assertEqual(periods.normalize_selection('this_year'), 'thisYear')
        self.assertEqual(periods.normalize_selection('ytd'), 'thisYear')

    def test_last_month_is_the_completed_previous_month(self):
        w = periods.resolve_trailing_window('lastMonth', self.today)
        self.assertEqual(w['startDate'].date().isoformat(), '2026-07-01')
        self.assertEqual(w['endDate'].date().isoformat(), '2026-07-31')
        # A finished month must not keep moving.
        self.assertFalse(w['isCurrent'])
        self.assertEqual(w['daysRemaining'], 0)

    def test_last_month_compares_against_the_month_before(self):
        w = periods.resolve_trailing_window('lastMonth', self.today)
        self.assertEqual(w['previousStartDate'].date().isoformat(), '2026-06-01')
        self.assertEqual(w['previousEndDate'].date().isoformat(), '2026-06-30')

    def test_this_year_runs_from_january(self):
        w = periods.resolve_trailing_window('thisYear', self.today)
        self.assertEqual(w['startDate'].date().isoformat(), '2026-01-01')
        self.assertEqual(w['endDate'].date().isoformat(), '2026-08-23')
        self.assertTrue(w['isCurrent'])

    def test_this_year_compares_against_last_year(self):
        w = periods.resolve_trailing_window('thisYear', self.today)
        self.assertEqual(w['previousStartDate'].date().isoformat(), '2025-01-01')
        self.assertEqual(w['previousEndDate'].date().isoformat(), '2025-12-31')

    def test_a_finished_month_is_not_forecastable(self):
        h = periods.resolve_forecast_horizon('lastMonth', self.today)
        self.assertFalse(h['isForecastable'])

    def test_this_year_forecasts_to_year_end(self):
        h = periods.resolve_forecast_horizon('thisYear', self.today)
        self.assertTrue(h['isForecastable'])
        self.assertEqual(h['endDate'].date().isoformat(), '2026-12-31')

    def test_this_month_still_behaves_as_before(self):
        w = periods.resolve_trailing_window('thisMonth', self.today)
        self.assertEqual(w['startDate'].date().isoformat(), '2026-08-01')
        self.assertTrue(w['isCurrent'])
