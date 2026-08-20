from datetime import datetime

from django.test import TestCase
from django.utils import timezone
from dateutil.relativedelta import relativedelta

from analytics.services.date_ranges import resolve
from analytics.services.behavior import build_behavior
from .fixtures import make_user, make_account, make_txn


class BehaviorTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)

    def test_late_night_want_flagged_impulse(self):
        # Yesterday at 23:30 — safely in the past so it falls inside the window.
        late = (timezone.now() - relativedelta(days=1)).replace(hour=23, minute=30)
        make_txn(self.user, self.acc, 'expense', '850', late, need='want', merchant_raw='Zomato')
        out = build_behavior(self.user, resolve(self.user, 'all_time'))
        self.assertEqual(out['impulse']['count'], 1)
        self.assertEqual(out['impulse']['total'], '850.00')
        self.assertEqual(out['impulse']['items'][0]['reason'], 'Late night')

    def test_recurring_merchant_detected_as_subscription(self):
        make_txn(self.user, self.acc, 'expense', '119', timezone.now(),
                 merchant_raw='Spotify', is_recurring=True, recurring_frequency='monthly')
        out = build_behavior(self.user, resolve(self.user, 'all_time'))
        names = [s['name'] for s in out['subscriptions']['items']]
        self.assertIn('Spotify', names)
        self.assertEqual(out['subscriptions']['monthly_total'], '119.00')
        self.assertEqual(out['subscriptions']['yearly_waste'], '1428.00')  # 119 * 12

    def test_inferred_subscription_by_cadence(self):
        # A chain of 3 monthly, similar-amount charges (>=2 consecutive 25-35d gaps).
        base = timezone.now() - relativedelta(months=4)
        make_txn(self.user, self.acc, 'expense', '199', base, merchant_raw='Netflix')
        make_txn(self.user, self.acc, 'expense', '199', base + relativedelta(days=30), merchant_raw='Netflix')
        make_txn(self.user, self.acc, 'expense', '199', base + relativedelta(days=60), merchant_raw='Netflix')
        out = build_behavior(self.user, resolve(self.user, 'all_time'))
        names = [s['name'] for s in out['subscriptions']['items']]
        self.assertIn('Netflix', names)

    def test_single_monthly_pair_not_flagged(self):
        # Only two charges (one gap) must NOT be treated as a subscription.
        base = timezone.now() - relativedelta(months=2)
        make_txn(self.user, self.acc, 'expense', '15600', base, merchant_raw='Zomato')
        make_txn(self.user, self.acc, 'expense', '15600', base + relativedelta(days=30), merchant_raw='Zomato')
        out = build_behavior(self.user, resolve(self.user, 'all_time'))
        names = [s['name'] for s in out['subscriptions']['items']]
        self.assertNotIn('Zomato', names)

    def test_ratios_present(self):
        make_txn(self.user, self.acc, 'expense', '1000', timezone.now())
        out = build_behavior(self.user, resolve(self.user, 'all_time'))
        self.assertIsInstance(out['weekend_spend_ratio'], float)
        self.assertIsInstance(out['night_spend_ratio'], float)
