from datetime import datetime

from django.test import TestCase
from django.utils import timezone

from analytics.services.date_ranges import resolve
from analytics.services.spending import build_spending
from .fixtures import make_user, make_account, make_txn, make_category


def aware(y, m, d, h=10):
    return timezone.make_aware(datetime(y, m, d, h, 0))


class SpendingTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)
        self.food = make_category('Food')
        self.shopping = make_category('Shopping')
        make_txn(self.user, self.acc, 'expense', '6000', aware(2026, 1, 2, 23),
                 category=self.food, need='need', merchant_raw='Zomato')
        make_txn(self.user, self.acc, 'expense', '4000', aware(2026, 1, 2, 23),
                 category=self.shopping, need='want', merchant_raw='Amazon')
        self.rr = resolve(self.user, 'custom', start_date='2026-01-01', end_date='2026-01-31')

    def test_categories_and_needs_wants(self):
        out = build_spending(self.user, self.rr)
        self.assertEqual(out['total_expense'], '10000.00')
        cats = {c['name']: c for c in out['categories']}
        self.assertEqual(cats['Food']['amount'], '6000.00')
        self.assertEqual(cats['Food']['percentage'], 60.0)
        self.assertEqual(cats['Shopping']['percentage'], 40.0)
        self.assertEqual(out['categories'][0]['name'], 'Food')  # sorted desc

        nw = out['needs_wants']
        self.assertEqual(nw['needs'], '6000.00')
        self.assertEqual(nw['wants'], '4000.00')
        self.assertEqual(nw['needs_ratio'], 60.0)

    def test_top_merchants_and_largest(self):
        out = build_spending(self.user, self.rr)
        top = out['top_merchants']
        self.assertEqual(top[0]['name'], 'Zomato')
        self.assertEqual(top[0]['amount'], '6000.00')
        self.assertEqual(out['largest']['merchant'], 'Zomato')
        self.assertEqual(out['largest']['category'], 'Food')
        self.assertEqual(out['largest']['purchase'], '6000.00')

    def test_peak_times_count_matches_txns(self):
        out = build_spending(self.user, self.rr)
        total_cells = sum(
            row['morning'] + row['afternoon'] + row['evening'] + row['night']
            for row in out['peak_times']
        )
        self.assertEqual(total_cells, 2)  # two expense txns bucketed
