"""
Money sources + cash API tests.

Views are called directly with APIRequestFactory + force_authenticate (the DRF test client
needs a MIDDLEWARE override in this project).
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from account.cash_models import CashCategory
from account.models import Account, AccountType
from api import money_views
from api.views import TransactionViewSet
from transaction.models import Category, Transaction


class MoneySourceTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('msuser', password='x')
        self.other = User.objects.create_user('otheruser', password='x')
        checking = AccountType.objects.create(name='Checking')
        credit = AccountType.objects.create(name='Credit')
        AccountType.objects.create(name='Splitwise')
        self.bank = Account.objects.create(
            user=self.user, type=checking, name='HDFC *6944',
            current_balance=Decimal('10832.68'))
        self.card = Account.objects.create(
            user=self.user, type=credit, name='Axis *1015',
            current_balance=Decimal('-8450.00'))
        self.food = Category.objects.create(name='Food & Drinks')
        self.shopping = Category.objects.create(name='Shopping')

    def _get(self, view, path, user=None, **kwargs):
        request = self.factory.get(path)
        force_authenticate(request, user=user or self.user)
        return view(request, **kwargs)

    # ---- carousel

    def test_lists_sources_in_tile_order_with_cash_last(self):
        response = self._get(money_views.money_sources_view, '/api/money-sources/')
        types = [s['source_type'] for s in response.data['sources']]
        self.assertEqual(types, ['BANK_ACCOUNT', 'CREDIT_CARD', 'CASH'])

    def test_cash_tile_present_even_with_no_cash(self):
        response = self._get(money_views.money_sources_view, '/api/money-sources/')
        cash = response.data['sources'][-1]
        self.assertEqual(cash['source_type'], 'CASH')
        self.assertEqual(cash['balance'], '0.00')

    def test_never_exposes_more_than_last_four_digits(self):
        response = self._get(money_views.money_sources_view, '/api/money-sources/')
        for source in response.data['sources']:
            masked = source['masked_identifier']
            if masked:
                self.assertTrue(masked.startswith('••'))
                self.assertEqual(len(''.join(c for c in masked if c.isdigit())), 4)
        # The full account name (which carries the digits) is never sent.
        self.assertNotIn('HDFC *6944', str(response.data))

    def test_card_outstanding_is_positive(self):
        response = self._get(money_views.money_sources_view, '/api/money-sources/')
        card = [s for s in response.data['sources'] if s['source_type'] == 'CREDIT_CARD'][0]
        self.assertEqual(card['outstanding'], '8450.00')
        self.assertEqual(card['balance_label'], 'Outstanding')
        self.assertEqual(card['display_name'], 'Axis Credit Card')

    def test_only_own_accounts_are_listed(self):
        AccountType.objects.get(name='Checking')
        Account.objects.create(user=self.other, type=self.bank.type,
                               name='SBI *9999', current_balance=Decimal('5.00'))
        response = self._get(money_views.money_sources_view, '/api/money-sources/')
        self.assertNotIn('9999', str(response.data))

    # ---- per-source summary

    def test_summary_nets_income_against_refund_adjusted_expense(self):
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='income', amount=Decimal('25000'),
                                   date='2026-08-03', description='Salary')
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='expense', amount=Decimal('320'),
                                   date='2026-08-02', description='Swiggy')
        Transaction.objects.create(user=self.user, account=self.bank, category=self.shopping,
                                   transaction_type='income', amount=Decimal('120'),
                                   is_refund=True, date='2026-08-04', description='Refund')
        response = self._get(money_views.account_source_view,
                             '/api/money-sources/account/1/', account_id=self.bank.id)
        summary = response.data['summary']
        self.assertEqual(summary['income'], '25000.00')   # refund excluded from income
        self.assertEqual(summary['expense'], '200.00')    # 320 - 120 refund
        self.assertEqual(summary['net'], '24800.00')

    def test_summary_respects_the_selected_period(self):
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='expense', amount=Decimal('999'),
                                   date='2026-07-15', description='July spend')
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='expense', amount=Decimal('100'),
                                   date='2026-08-15', description='August spend')
        response = self._get(
            money_views.account_source_view,
            '/api/money-sources/account/1/?date_from=2026-08-01&date_to=2026-08-31',
            account_id=self.bank.id)
        self.assertEqual(response.data['summary']['expense'], '100.00')

    def test_other_users_account_is_not_readable(self):
        foreign = Account.objects.create(user=self.other, type=self.bank.type,
                                         name='SBI *9999', current_balance=Decimal('1'))
        response = self._get(money_views.account_source_view,
                             f'/api/money-sources/account/{foreign.id}/',
                             account_id=foreign.id)
        self.assertEqual(response.status_code, 404)

    # ---- insights

    def test_insights_group_spend_by_category_and_merchant(self):
        Transaction.objects.create(user=self.user, account=self.bank, category=self.shopping,
                                   transaction_type='expense', amount=Decimal('1299'),
                                   date='2026-08-04', description='Amazon Pay',
                                   merchant_raw='Amazon Pay')
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='expense', amount=Decimal('320'),
                                   date='2026-08-02', description='Swiggy',
                                   merchant_raw='Swiggy')
        response = self._get(money_views.account_insights_view,
                             f'/api/money-sources/account/{self.bank.id}/insights/',
                             account_id=self.bank.id)
        self.assertEqual(response.data['categories'][0]['name'], 'Shopping')
        self.assertEqual(response.data['categories'][0]['amount'], '1299.00')
        self.assertEqual(response.data['top_merchants'][0]['name'], 'Amazon Pay')
        self.assertEqual(response.data['total_expense'], '1619.00')

    def test_insights_are_empty_rather_than_invented_when_there_is_no_data(self):
        response = self._get(money_views.account_insights_view,
                             f'/api/money-sources/account/{self.bank.id}/insights/',
                             account_id=self.bank.id)
        self.assertEqual(response.data['categories'], [])
        self.assertEqual(response.data['top_merchants'], [])

    # ---- transaction search (used by the source detail filter sheet)

    def test_transaction_search_matches_description_and_category(self):
        Transaction.objects.create(user=self.user, account=self.bank, category=self.food,
                                   transaction_type='expense', amount=Decimal('320'),
                                   date='2026-08-02', description='Swiggy order')
        Transaction.objects.create(user=self.user, account=self.bank, category=self.shopping,
                                   transaction_type='expense', amount=Decimal('1299'),
                                   date='2026-08-04', description='Amazon Pay')

        def search(term):
            request = self.factory.get(f'/api/transactions/?search={term}')
            force_authenticate(request, user=self.user)
            return TransactionViewSet.as_view({'get': 'list'})(request).data['results']

        self.assertEqual(len(search('swiggy')), 1)          # description, case-insensitive
        self.assertEqual(len(search('Food')), 1)            # category name
        self.assertEqual(len(search('nothinghere')), 0)


class CashTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('cashuser', password='x')

    def _call(self, view, method, path, data=None, **kwargs):
        request = getattr(self.factory, method)(path, data, format='json')
        force_authenticate(request, user=self.user)
        return view(request, **kwargs)

    def test_add_categories_and_total_is_their_sum(self):
        for name, amount in [('Education Cash', '5000'), ('Travel Cash', '2000'),
                             ('Emergency Cash', '3000')]:
            response = self._call(money_views.cash_categories_view, 'post',
                                  '/api/cash/categories/', {'name': name, 'amount': amount})
            self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['total'], '10000.00')
        self.assertEqual(len(response.data['categories']), 3)

    def test_edit_updates_the_total_immediately(self):
        create = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                            {'name': 'Travel Cash', 'amount': '2000'})
        cat_id = create.data['categories'][0]['id']
        response = self._call(money_views.cash_category_detail_view, 'patch',
                              f'/api/cash/categories/{cat_id}/', {'amount': '3500'}, pk=cat_id)
        self.assertEqual(response.data['total'], '3500.00')

    def test_delete_is_soft_and_frees_the_name(self):
        create = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                            {'name': 'Travel Cash', 'amount': '2000'})
        cat_id = create.data['categories'][0]['id']
        response = self._call(money_views.cash_category_detail_view, 'delete',
                              f'/api/cash/categories/{cat_id}/', pk=cat_id)
        self.assertEqual(response.data['total'], '0.00')
        self.assertEqual(response.data['categories'], [])
        self.assertTrue(CashCategory.objects.filter(id=cat_id, is_active=False).exists())
        # The name is reusable once the old pot is gone.
        again = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                           {'name': 'Travel Cash', 'amount': '900'})
        self.assertEqual(again.status_code, 201)

    def test_duplicate_active_name_is_rejected(self):
        self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                   {'name': 'Travel Cash', 'amount': '2000'})
        response = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                              {'name': 'travel cash', 'amount': '10'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'DUPLICATE_NAME')

    def test_negative_amount_is_rejected(self):
        response = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                              {'name': 'Bad', 'amount': '-5'})
        self.assertEqual(response.status_code, 400)

    def test_cash_is_never_derived_from_transactions(self):
        """Cash must stay manual: a transaction must not change the cash total."""
        checking = AccountType.objects.create(name='Checking')
        account = Account.objects.create(user=self.user, type=checking, name='HDFC *1111',
                                         current_balance=Decimal('100'))
        self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                   {'name': 'Wallet', 'amount': '500'})
        Transaction.objects.create(user=self.user, account=account,
                                   transaction_type='expense', amount=Decimal('250'),
                                   date=date.today(), description='Cash withdrawal')
        request = self.factory.get('/api/cash/categories/')
        force_authenticate(request, user=self.user)
        self.assertEqual(money_views.cash_categories_view(request).data['total'], '500.00')

    def test_notes_and_date_round_trip(self):
        when = (date.today() - timedelta(days=2)).isoformat()
        response = self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                              {'name': 'Education Cash', 'amount': '5000',
                               'notes': 'For school fees & books', 'date': when})
        cat = response.data['categories'][0]
        self.assertEqual(cat['notes'], 'For school fees & books')
        self.assertEqual(cat['date'], when)

    def test_one_users_cash_is_invisible_to_another(self):
        self._call(money_views.cash_categories_view, 'post', '/api/cash/categories/',
                   {'name': 'Mine', 'amount': '100'})
        stranger = User.objects.create_user('stranger', password='x')
        request = self.factory.get('/api/cash/categories/')
        force_authenticate(request, user=stranger)
        self.assertEqual(money_views.cash_categories_view(request).data['total'], '0.00')
