"""Reproduction: the deployed mobile app sends legacy `goal` (not `goal_id`).

The API must accept `goal` as an alias so attaching a goal actually links it
and updates the goal total.

Run:
  /Users/chetanpatel/spending_tracker/venv/bin/python manage.py test api.tests_goal_alias_repro
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from account.models import Account, AccountType
from account.goal_models import Goal, GoalContribution
from transaction.models import Transaction


MINIMAL_MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]


@override_settings(MIDDLEWARE=MINIMAL_MIDDLEWARE)
class GoalLegacyAliasTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='919691167908', password='pw')
        self.client.force_authenticate(user=self.user)
        acct_type = AccountType.objects.create(name='Savings')
        self.account = Account.objects.create(
            user=self.user, name='Main', type=acct_type, current_balance=Decimal('0.00')
        )
        self.goal = Goal.objects.create(
            user=self.user, name='Home', target_amount=Decimal('300000.00'),
            current_amount=Decimal('0.00'), timeline_months=24,
        )
        self.txn = Transaction.objects.create(
            user=self.user, account=self.account, transaction_type='expense',
            amount=Decimal('3000.00'), description='Devshree Patel', date=timezone.now(),
        )

    def test_put_with_legacy_goal_field_links_and_updates(self):
        # Exactly what the deployed app sends: PUT with 'goal' (not 'goal_id').
        resp = self.client.put(
            f'/api/transactions/{self.txn.id}/',
            {'transaction_type': 'expense', 'amount': '3000.00', 'goal': self.goal.id},
            format='json',
        )
        self.assertIn(resp.status_code, (200, 202), resp.content)

        self.txn.refresh_from_db()
        self.goal.refresh_from_db()
        print(f"\nAFTER PUT(goal) -> txn.goal_id={self.txn.goal_id} "
              f"goal.current={self.goal.current_amount} "
              f"contribs={GoalContribution.objects.filter(transaction=self.txn).count()}")
        self.assertEqual(self.txn.goal_id, self.goal.id)
        self.assertEqual(self.goal.current_amount, Decimal('3000.00'))
        self.assertEqual(GoalContribution.objects.filter(transaction=self.txn).count(), 1)

    def test_patch_with_legacy_goal_field_links(self):
        resp = self.client.patch(
            f'/api/transactions/{self.txn.id}/', {'goal': self.goal.id}, format='json',
        )
        self.assertIn(resp.status_code, (200, 202), resp.content)
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.current_amount, Decimal('3000.00'))

    def test_create_with_legacy_goal_field_links(self):
        resp = self.client.post(
            '/api/transactions/',
            {'user': self.user.id, 'account': self.account.id,
             'transaction_type': 'expense', 'amount': '500.00',
             'date': timezone.now().isoformat(), 'goal': self.goal.id},
            format='json',
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.current_amount, Decimal('500.00'))

    def test_ownership_still_enforced_via_alias(self):
        # A goal owned by someone else must be rejected even via the legacy field.
        other = User.objects.create_user(username='other', password='pw')
        other_goal = Goal.objects.create(
            user=other, name='NotYours', target_amount=Decimal('1000.00'),
            current_amount=Decimal('0.00'), timeline_months=6,
        )
        resp = self.client.patch(
            f'/api/transactions/{self.txn.id}/', {'goal': other_goal.id}, format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.txn.refresh_from_db()
        self.assertIsNone(self.txn.goal_id)
