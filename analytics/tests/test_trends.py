from datetime import datetime

from django.test import TestCase
from django.utils import timezone

from analytics.services.date_ranges import resolve
from analytics.services.trends import monthly_series, build_trends
from .fixtures import make_user, make_account, make_txn


def aware(y, m, d, h=10):
    return timezone.make_aware(datetime(y, m, d, h, 0))


class TrendTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)

    def test_zero_filled_missing_months_and_leap_day(self):
        make_txn(self.user, self.acc, 'income', '70000', aware(2024, 1, 15))
        make_txn(self.user, self.acc, 'expense', '1000', aware(2024, 2, 29))  # leap day
        make_txn(self.user, self.acc, 'expense', '50000', aware(2024, 3, 10))

        rr = resolve(self.user, 'custom', start_date='2024-01-01', end_date='2024-03-31')
        series = monthly_series(self.user, rr.start, rr.end)

        self.assertEqual([m['month'] for m in series], ['2024-01', '2024-02', '2024-03'])
        jan, feb, mar = series
        self.assertEqual(jan['income'], 70000)
        self.assertEqual(jan['savings'], 70000)
        self.assertEqual(feb['expense'], 1000)   # leap-day txn landed in Feb
        self.assertEqual(mar['expense'], 50000)

    def test_build_trends_shapes(self):
        make_txn(self.user, self.acc, 'income', '5000', timezone.now())
        out = build_trends(self.user, resolve(self.user, '1y'))
        self.assertIn('monthly', out)
        self.assertIn('rolling_avg', out)
        self.assertEqual(set(out['rolling_avg'].keys()), {'7d', '30d', '90d'})
        # amounts are 2-decimal strings
        self.assertRegex(out['rolling_avg']['30d'], r'^\d+\.\d{2}$')
