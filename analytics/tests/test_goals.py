from django.test import TestCase
from django.utils import timezone
from dateutil.relativedelta import relativedelta

from analytics.services.date_ranges import resolve
from analytics.services.goals import build_goals
from .fixtures import make_user, make_account, make_txn, make_goal


class GoalTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)
        # Recent savings history so affordability/forecast are non-trivial.
        now = timezone.now()
        for i in range(3):
            d = now - relativedelta(months=i)
            make_txn(self.user, self.acc, 'income', '50000', d)
            make_txn(self.user, self.acc, 'expense', '30000', d)
        self.goal = make_goal(self.user, name='Emergency Fund', target='150000',
                              current='95000', timeline_months=12)

    def test_goal_progress_and_probability(self):
        out = build_goals(self.user, resolve(self.user, 'all_time'))
        self.assertEqual(len(out['goals']), 1)
        g = out['goals'][0]
        self.assertEqual(g['name'], 'Emergency Fund')
        self.assertEqual(g['current'], '95000.00')
        self.assertEqual(g['target'], '150000.00')
        self.assertEqual(g['progress'], 63.3)          # 95000/150000
        self.assertEqual(g['remaining'], '55000.00')
        self.assertTrue(0 <= g['probability'] <= 100)
        self.assertIn(g['status'], ['On Track', 'Needs Focus', 'At Risk', 'Unlikely'])

    def test_summary_and_forecast(self):
        out = build_goals(self.user, resolve(self.user, 'all_time'))
        self.assertEqual(
            out['summary']['on_track'] + out['summary']['needs_focus'] + out['summary']['at_risk'],
            1,
        )
        self.assertEqual(len(out['forecast']), 3)
        self.assertRegex(out['forecast'][0]['savings'], r'^\d+\.\d{2}$')
