"""
Analytics Engine v3 (simple-truth model) — spec §24 test cases.

Pure fixtures + engine.calculate with an injected `today`. No API client, so no
MIDDLEWARE override needed.
"""
from datetime import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from analytics.services import engine

AUG31 = timezone.make_aware(datetime(2026, 8, 31, 20, 0))
AUG20 = timezone.make_aware(datetime(2026, 8, 20, 20, 0))


def d(day, hour=12):
    return timezone.make_aware(datetime(2026, 8, day, hour, 0))


class EngineV3Test(TestCase):
    def setUp(self):
        from account.models import Account
        from transaction.models import Category
        self.user = User.objects.create_user('v3', password='x')
        self.acct = Account.objects.create(user=self.user, name='HDFC', current_balance=Decimal('40000.00'))
        self.food = Category.objects.create(name='Food & Dining')
        self.rent = Category.objects.create(name='Rent')

    def _income(self, amount, day=1):
        from transaction.models import Transaction
        Transaction.objects.create(user=self.user, account=self.acct, transaction_type='income',
                                   amount=Decimal(amount), date=d(day))

    def _expense(self, amount, category=None, day=10):
        from transaction.models import Transaction
        Transaction.objects.create(user=self.user, account=self.acct, category=category or self.food,
                                   transaction_type='expense', amount=Decimal(amount), date=d(day))

    def _budget(self, category, amount):
        from transaction.models import Budget, BudgetItem
        b, _ = Budget.objects.get_or_create(
            user=self.user, name='Aug', defaults=dict(amount=Decimal('0'), period='monthly',
            start_date=datetime(2026, 8, 1).date(), end_date=datetime(2026, 8, 31).date()))
        BudgetItem.objects.create(budget=b, category=category, name=category.name, planned_amount=Decimal(amount))
        return b

    # ---- Test 1: healthy month ----
    def test_healthy_month(self):
        self._income('50000', 1)
        self._expense('30000', self.food, 10)
        self._budget(self.food, '35000')
        r = engine.calculate(self.user, 'this_month', today=AUG31)
        fh = r['financialHealth']
        self.assertTrue(fh['available'])
        self.assertEqual(fh['savings_rate'], 40)
        self.assertGreaterEqual(fh['score'], 80)          # Strong
        self.assertEqual(fh['state'], 'green')
        bp = r['budgetPerformance']
        self.assertTrue(bp['available'])
        self.assertEqual(bp['utilization'], 86)           # 30000/35000
        self.assertEqual(bp['state'], 'green')

    # ---- Test 2: overspending ----
    def test_overspending(self):
        self._income('50000', 1)
        self._expense('55000', self.food, 10)
        self._budget(self.food, '45000')
        r = engine.calculate(self.user, 'this_month', today=AUG31)
        fh = r['financialHealth']
        self.assertEqual(fh['state'], 'red')
        self.assertIn('more than you earned', fh['insight'])
        bp = r['budgetPerformance']
        self.assertGreater(bp['utilization'], 100)
        self.assertEqual(bp['state'], 'red')

    # ---- Test 3: no budget, no goals ----
    def test_no_budget_no_goals(self):
        self._income('50000', 1)
        self._expense('30000', self.food, 10)
        r = engine.calculate(self.user, 'this_month', today=AUG31)
        self.assertTrue(r['financialHealth']['available'])   # still works
        self.assertFalse(r['budgetPerformance']['available'])
        self.assertEqual(r['budgetPerformance']['message'], 'No budget yet')

    # ---- Test 7: zero income ----
    def test_zero_income(self):
        self._expense('5000', self.food, 10)
        fh = engine.calculate(self.user, 'this_month', today=AUG31)['financialHealth']
        self.assertFalse(fh['available'])
        self.assertEqual(fh['reason'], 'no_income')

    # ---- Test 8: no data ----
    def test_no_data(self):
        self.acct.current_balance = Decimal('0.00'); self.acct.save()
        r = engine.calculate(self.user, 'this_month', today=AUG31)
        self.assertFalse(r['financialHealth']['available'])
        self.assertFalse(r['moneyForecast']['available'])
        self.assertFalse(r['safeToSpend']['available'])

    # ---- Test 6: budget double-count prevention (safe to spend reserves REMAINING budget) ----
    def test_budget_no_double_count(self):
        self._income('50000', 1)
        self._expense('7000', self.food, 5)        # spent 7000 of a 10000 food budget
        self._budget(self.food, '10000')
        r = engine.calculate(self.user, 'this_month', today=AUG20)  # mid-month, days remain
        commit = r['safeToSpend']['breakdown']['budget_commitments']
        self.assertEqual(Decimal(commit), Decimal('3000.00'))       # remaining budget, NOT 10000

    # ---- Test 9: partial-period budget proration ----
    def test_partial_period_proration(self):
        self._income('50000', 1)
        self._budget(self.food, '30000')           # monthly budget
        # custom 7-day window inside the month
        r = engine.calculate(self.user, 'custom', start_date=datetime(2026, 8, 1).date(),
                             end_date=datetime(2026, 8, 7).date(), today=timezone.make_aware(datetime(2026, 9, 1, 12, 0)))
        tb = Decimal(r['budgetPerformance']['total_budget'])
        # 30000 * 7 overlap days / 31 budget days ≈ 6774
        self.assertTrue(Decimal('6000') <= tb <= Decimal('7200'), f'prorated budget was {tb}')
