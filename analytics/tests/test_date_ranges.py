from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from analytics.services.date_ranges import resolve, InvalidDateRange
from .fixtures import make_user


class DateRangeTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_default_is_this_month(self):
        rr = resolve(self.user)
        self.assertEqual(rr.key, 'this_month')
        self.assertEqual(rr.start.day, 1)

    def test_ui_label_aliases(self):
        self.assertEqual(resolve(self.user, 'This Week').key, '7d')
        self.assertEqual(resolve(self.user, 'Past 3 Months').key, '90d')
        self.assertEqual(resolve(self.user, 'Custom Range',
                                 start_date='2026-01-01', end_date='2026-01-31').key, 'custom')

    def test_previous_period_is_equal_and_preceding(self):
        rr = resolve(self.user, 'custom', start_date='2026-03-01', end_date='2026-03-31')
        self.assertTrue(rr.has_comparison)
        self.assertEqual(rr.prev_end, rr.start)
        self.assertEqual(rr.end - rr.start, rr.prev_end - rr.prev_start)

    def test_all_time_has_no_comparison(self):
        rr = resolve(self.user, 'all_time')
        self.assertFalse(rr.has_comparison)

    def test_invalid_range_raises(self):
        with self.assertRaises(InvalidDateRange):
            resolve(self.user, 'last_decade')

    def test_custom_requires_both_dates(self):
        with self.assertRaises(InvalidDateRange):
            resolve(self.user, 'custom', start_date='2026-01-01')

    def test_custom_rejects_reversed_dates(self):
        with self.assertRaises(InvalidDateRange):
            resolve(self.user, 'custom', start_date='2026-02-01', end_date='2026-01-01')
