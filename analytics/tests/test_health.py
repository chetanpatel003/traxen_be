from datetime import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from analytics.services.date_ranges import resolve
from analytics.services.health import build_health
from .fixtures import make_user, make_account, make_txn, make_goal, make_budget, make_category


def aware(y, m, d, h=10):
    return timezone.make_aware(datetime(y, m, d, h, 0))


class HealthScoreTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)
        self.food = make_category('Food')
        # Two months of income/expense so stability components are computable.
        make_txn(self.user, self.acc, 'income', '60000', aware(2026, 1, 15))
        make_txn(self.user, self.acc, 'expense', '30000', aware(2026, 1, 16), category=self.food, need='need')
        make_txn(self.user, self.acc, 'expense', '10000', aware(2026, 1, 17), need='want')
        make_txn(self.user, self.acc, 'income', '80000', aware(2026, 2, 15))
        make_txn(self.user, self.acc, 'expense', '25000', aware(2026, 2, 16), category=self.food, need='need')
        make_txn(self.user, self.acc, 'expense', '15000', aware(2026, 2, 17), need='want')
        make_goal(self.user, target='100000', current='50000')  # 50% progress
        self.rr = resolve(self.user, 'custom', start_date='2026-01-01', end_date='2026-02-28')

    def _components(self, out):
        return {c['key']: c for c in out['components']}

    def test_renormalizes_when_budget_and_ef_absent(self):
        out = build_health(self.user, self.rr)
        comps = self._components(out)
        self.assertFalse(comps['emergency_fund']['available'])
        self.assertFalse(comps['budget_adherence']['available'])
        self.assertTrue(comps['savings_rate']['available'])
        self.assertTrue(comps['goal_progress']['available'])
        self.assertTrue(comps['needs_vs_wants']['available'])
        self.assertTrue(comps['income_stability']['available'])
        self.assertTrue(comps['expense_stability']['available'])
        self.assertTrue(0 <= out['score'] <= 100)
        # goal at 50% -> 0.5 * 15 = 7.5
        self.assertEqual(comps['goal_progress']['score'], 7.5)

    def test_emergency_fund_available_when_target_set(self):
        profile = self.user.profile
        profile.emergency_fund_target = Decimal('100000')
        profile.emergency_fund_current = Decimal('50000')
        profile.save()
        comps = self._components(build_health(self.user, self.rr))
        self.assertTrue(comps['emergency_fund']['available'])
        self.assertEqual(comps['emergency_fund']['score'], 10.0)  # 0.5 * 20

    def test_budget_adherence_available_with_budget(self):
        make_budget(self.user, amount='40000', category=self.food)
        comps = self._components(build_health(self.user, self.rr))
        self.assertTrue(comps['budget_adherence']['available'])

    def test_empty_user_returns_valid_zero(self):
        empty = make_user()
        out = build_health(empty, resolve(empty, 'all_time'))
        self.assertEqual(out['score'], 0)
        self.assertEqual(out['status'], 'Critical')
        self.assertTrue(all(not c['available'] for c in out['components']))
