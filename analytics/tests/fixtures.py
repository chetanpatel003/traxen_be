"""Builders for golden analytics test datasets."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from account.models import Account, UserProfile
from account.goal_models import Goal, GoalContribution
from transaction.models import Transaction, Category, Budget

_user_seq = 0


def make_user(username=None, with_profile=True):
    global _user_seq
    _user_seq += 1
    username = username or f"tester{_user_seq}"
    user = User.objects.create(username=username)
    if with_profile:
        # A post_save signal may already have created the profile; stay idempotent.
        UserProfile.objects.get_or_create(user=user)
    return user


def make_account(user, name='Bank', balance='0.00'):
    return Account.objects.create(user=user, name=name, current_balance=Decimal(balance))


def make_category(name, is_expense=True):
    return Category.objects.get_or_create(name=name, defaults={'is_expense': is_expense})[0]


def make_txn(user, account, ttype, amount, date, *, category=None, need='need',
             merchant_raw='', is_refund=False, is_transfer=False, is_recurring=False,
             recurring_frequency=None):
    return Transaction.objects.create(
        user=user,
        account=account,
        transaction_type=ttype,
        amount=Decimal(str(amount)),
        date=date,
        category=category,
        need_or_want=need,
        merchant_raw=merchant_raw,
        is_refund=is_refund,
        is_transfer=is_transfer,
        is_recurring=is_recurring,
        recurring_frequency=recurring_frequency,
    )


def make_goal(user, name='Goal', target='100000', current='0', timeline_months=12, status='active'):
    goal = Goal.objects.create(
        user=user, name=name,
        target_amount=Decimal(target),
        current_amount=Decimal('0.00'),
        timeline_months=timeline_months,
        status=status,
    )
    if Decimal(current) > 0:
        # Route through a contribution so goal.current_amount and history stay in sync.
        GoalContribution.objects.create(goal=goal, amount=Decimal(current), contribution_date=timezone.now())
        goal.refresh_from_db()
    return goal


def make_budget(user, amount, category=None, period='monthly', start_date=None):
    return Budget.objects.create(
        user=user,
        category=category,
        amount=Decimal(str(amount)),
        period=period,
        start_date=start_date or timezone.now().date(),
    )
