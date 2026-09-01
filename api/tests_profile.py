"""Settings self-profile and manual balance adjustment."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from account.goal_models import Goal
from account.models import Account, AccountType, UserProfile
from api import profile_views
from transaction.models import Budget, Transaction


class MeViewTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('me', password='x', email='old@example.com',
                                             first_name='Shahbaz', last_name='Ahmad')
        self.profile, _ = UserProfile.objects.get_or_create(
            user=self.user, defaults={'phone_number': '+919876543210'})
        self.profile.phone_number = '+919876543210'
        self.profile.streak_count = 23
        self.profile.email_verified = True
        self.profile.sync_enabled = True
        self.profile.save()

    def call(self, method='get', data=None):
        request = getattr(self.factory, method)('/api/auth/me/', data, format='json')
        force_authenticate(request, user=self.user)
        return profile_views.me_view(request)

    def test_returns_identity_and_settings_counts(self):
        checking = AccountType.objects.create(name='Checking')
        credit = AccountType.objects.create(name='Credit')
        cash_type = AccountType.objects.create(name='Cash')
        Account.objects.create(user=self.user, type=checking, name='SBI *7717')
        Account.objects.create(user=self.user, type=credit, name='ICICI *1234')
        Account.objects.create(user=self.user, type=cash_type, name='Wallet')  # not counted
        Goal.objects.create(user=self.user, name='iPhone', target_amount=Decimal('120000'),
                            timeline_months=12, status='active')
        Budget.objects.create(user=self.user, name='August', amount=Decimal('33500'),
                              start_date=timezone.now().date(), is_active=True)

        data = self.call().data
        self.assertEqual(data['name'], 'Shahbaz Ahmad')
        self.assertEqual(data['phone_number'], '+919876543210')
        self.assertTrue(data['email_verified'])
        self.assertEqual(data['stats']['streak_days'], 23)
        self.assertEqual(data['stats']['active_goals'], 1)
        self.assertEqual(data['stats']['active_budgets'], 1)
        # Cash is manual and Splitwise is an integration — neither is a card.
        self.assertEqual(data['stats']['accounts_and_cards'], 2)

    def test_updates_name_and_sync_toggle(self):
        data = self.call('patch', {'name': 'Shahbaz K Ahmad', 'sync_enabled': False}).data
        self.assertEqual(data['name'], 'Shahbaz K Ahmad')
        self.assertFalse(data['sync_enabled'])
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Shahbaz')
        self.assertEqual(self.user.last_name, 'K Ahmad')

    def test_changing_email_clears_verification(self):
        response = self.call('patch', {'email': 'new@example.com'})
        self.assertEqual(response.data['email'], 'new@example.com')
        self.assertFalse(response.data['email_verified'])

    def test_keeping_the_same_email_keeps_verification(self):
        response = self.call('patch', {'email': 'old@example.com'})
        self.assertTrue(response.data['email_verified'])

    def test_changing_phone_clears_phone_verification(self):
        self.profile.phone_verified = True
        self.profile.save()
        response = self.call('patch', {'phone_number': '+919999999999'})
        self.assertEqual(response.data['phone_number'], '+919999999999')
        self.assertFalse(response.data['phone_verified'])

    def test_duplicate_email_is_rejected(self):
        User.objects.create_user('other', password='x', email='taken@example.com')
        response = self.call('patch', {'email': 'taken@example.com'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'EMAIL_TAKEN')

    def test_empty_name_is_rejected(self):
        response = self.call('patch', {'name': '   '})
        self.assertEqual(response.status_code, 400)

    def test_counts_are_per_user(self):
        stranger = User.objects.create_user('stranger', password='x')
        Goal.objects.create(user=stranger, name='Theirs', target_amount=Decimal('100'),
                            timeline_months=6, status='active')
        self.assertEqual(self.call().data['stats']['active_goals'], 0)


class AdjustBalanceTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('balancer', password='x')
        checking = AccountType.objects.create(name='Checking')
        self.account = Account.objects.create(
            user=self.user, type=checking, name='SBI *7717',
            current_balance=Decimal('1000.00'))

    def call(self, data, pk=None):
        request = self.factory.post(f'/api/accounts/{pk or self.account.id}/adjust-balance/',
                                    data, format='json')
        force_authenticate(request, user=self.user)
        return profile_views.adjust_balance_view(request, pk=pk or self.account.id)

    def test_increase_records_an_income_adjustment(self):
        response = self.call({'balance': '1320.00', 'note': 'End of month count'})
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal('1320.00'))
        txn = Transaction.objects.get(id=response.data['transaction_id'])
        self.assertEqual(txn.transaction_type, 'income')
        self.assertEqual(txn.amount, Decimal('320.00'))
        self.assertEqual(txn.description, 'End of month count')

    def test_decrease_records_an_expense_adjustment(self):
        response = self.call({'balance': '750.50'})
        txn = Transaction.objects.get(id=response.data['transaction_id'])
        self.assertEqual(txn.transaction_type, 'expense')
        self.assertEqual(txn.amount, Decimal('249.50'))
        self.assertEqual(txn.description, 'Balance adjustment')

    def test_the_adjustment_explains_the_new_balance(self):
        """The point of routing through a transaction: history still adds up."""
        self.call({'balance': '1320.00'})
        self.account.refresh_from_db()
        total = sum((t.amount if t.transaction_type == 'income' else -t.amount)
                    for t in Transaction.objects.filter(account=self.account))
        self.assertEqual(Decimal('1000.00') + total, self.account.current_balance)

    def test_no_change_creates_no_transaction(self):
        response = self.call({'balance': '1000.00'})
        self.assertIsNone(response.data['transaction_id'])
        self.assertEqual(Transaction.objects.filter(account=self.account).count(), 0)

    def test_invalid_balance_is_rejected(self):
        self.assertEqual(self.call({'balance': 'abc'}).status_code, 400)

    def test_another_users_account_is_not_adjustable(self):
        stranger = User.objects.create_user('stranger2', password='x')
        foreign = Account.objects.create(user=stranger, type=self.account.type,
                                         name='Theirs *1111', current_balance=Decimal('5'))
        self.assertEqual(self.call({'balance': '999'}, pk=foreign.id).status_code, 404)
        foreign.refresh_from_db()
        self.assertEqual(foreign.current_balance, Decimal('5'))

    def test_a_supplied_date_is_used(self):
        response = self.call({'balance': '1100', 'date': '2026-08-12'})
        txn = Transaction.objects.get(id=response.data['transaction_id'])
        # Compared in LOCAL time, because the date the user picked is a local date.
        # `txn.date` is stored in UTC, so midnight on the 12th in IST is 18:30 on the
        # 11th in UTC — reading .date() off it directly asserts the wrong calendar.
        self.assertEqual(
            timezone.localtime(txn.date).date().isoformat(), '2026-08-12')
