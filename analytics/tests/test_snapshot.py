from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from analytics.services.date_ranges import resolve
from analytics.services.snapshot import build_overview
from analytics.services.transfers import AnalyticsScope, detect_transfer_ids
from transaction.models import Transaction
from .fixtures import make_user, make_account, make_txn


class SnapshotTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user, name='Bank', balance='125000.00')
        self.now = timezone.now()

    def _overview(self):
        return build_overview(self.user, resolve(self.user, 'all_time'))

    def test_income_expense_savings_rate(self):
        make_txn(self.user, self.acc, 'income', '75000', self.now)
        make_txn(self.user, self.acc, 'expense', '52000', self.now)
        out = self._overview()
        self.assertEqual(out['income'], '75000.00')
        self.assertEqual(out['expense'], '52000.00')
        self.assertEqual(out['net_savings'], '23000.00')
        self.assertEqual(out['savings_rate'], 30.67)  # 23000/75000
        self.assertEqual(out['cash_flow'], '23000.00')
        self.assertEqual(out['total_balance'], '125000.00')

    def test_zero_income_gives_zero_rate_no_crash(self):
        make_txn(self.user, self.acc, 'expense', '4000', self.now)
        out = self._overview()
        self.assertEqual(out['income'], '0.00')
        self.assertEqual(out['savings_rate'], 0.0)
        self.assertEqual(out['net_savings'], '-4000.00')

    def test_refund_reduces_expense_and_is_not_income(self):
        make_txn(self.user, self.acc, 'income', '75000', self.now)
        make_txn(self.user, self.acc, 'expense', '52000', self.now)
        # A ₹2000 refund credited back (is_refund).
        make_txn(self.user, self.acc, 'income', '2000', self.now, is_refund=True)
        out = self._overview()
        self.assertEqual(out['income'], '75000.00')       # refund not counted as income
        self.assertEqual(out['expense'], '50000.00')      # expense reduced by refund
        self.assertEqual(out['net_savings'], '25000.00')

    def test_internal_transfer_excluded(self):
        acc2 = make_account(self.user, name='Wallet')
        make_txn(self.user, self.acc, 'expense', '5000', self.now)
        make_txn(self.user, acc2, 'income', '5000', self.now + timedelta(hours=1))
        scope = AnalyticsScope(self.user, self.now - timedelta(days=1), self.now + timedelta(days=1))
        self.assertEqual(len(scope.transfer_ids), 2)
        self.assertEqual(scope.income_total(), 0)
        self.assertEqual(scope.expense_total(), 0)

    def test_explicit_transfer_flag_excluded(self):
        # A single expense marked is_transfer must be dropped from spending totals,
        # even without a matching opposite leg (heuristic wouldn't catch it).
        make_txn(self.user, self.acc, 'income', '75000', self.now)
        make_txn(self.user, self.acc, 'expense', '9999', self.now, is_transfer=True)
        out = self._overview()
        self.assertEqual(out['expense'], '0.00')
        self.assertEqual(out['income'], '75000.00')

    def test_transfer_not_flagged_across_gt_24h(self):
        acc2 = make_account(self.user, name='Wallet')
        make_txn(self.user, self.acc, 'expense', '5000', self.now)
        make_txn(self.user, acc2, 'income', '5000', self.now + timedelta(hours=30))
        base = Transaction.objects.filter(user=self.user)
        self.assertEqual(len(detect_transfer_ids(base)), 0)

    def test_comparison_populated_for_bounded_range(self):
        # current window
        now = timezone.now()
        make_txn(self.user, self.acc, 'income', '100', now)
        rr = resolve(self.user, '30d')
        out = build_overview(self.user, rr)
        self.assertIn('comparison', out)
        self.assertIsNotNone(out['comparison'])
        self.assertIn('income_change', out['comparison'])
