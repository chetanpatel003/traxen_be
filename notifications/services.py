"""
High-level notification event helpers.

Each helper checks the user's preferences, writes a NotificationLog, and
dispatches to their active devices via push_service. These NEVER raise to the
caller — a notification failure must never break transaction creation or any
other business logic.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from .models import DeviceToken, NotificationPreference, NotificationLog
from .push_service import send_to_tokens

logger = logging.getLogger(__name__)


def get_prefs(user):
    prefs, _ = NotificationPreference.objects.get_or_create(user=user)
    return prefs


def _active_tokens(user):
    return list(
        DeviceToken.objects.filter(user=user, is_active=True).values_list('token', flat=True)
    )


def _in_quiet_hours(prefs):
    if not (prefs.quiet_hours_enabled and prefs.quiet_hours_start and prefs.quiet_hours_end):
        return False
    now = timezone.localtime().time()
    start, end = prefs.quiet_hours_start, prefs.quiet_hours_end
    if start <= end:
        return start <= now <= end
    return now >= start or now <= end  # overnight window


def _dispatch(user, ntype, title, body, data, transaction=None):
    """Persist a log row and push to all active devices. Returns the log."""
    log = NotificationLog.objects.create(
        user=user, type=ntype, title=title, body=body,
        data=data, transaction=transaction, status='queued',
    )
    tokens = _active_tokens(user)
    if not tokens:
        log.status = 'skipped'
        log.error = 'no active devices'
        log.save(update_fields=['status', 'error'])
        return log

    success, failure, invalid = send_to_tokens(tokens, title, body, data)
    if invalid:
        DeviceToken.objects.filter(token__in=invalid).update(is_active=False)

    # In placeholder mode success/failure are both 0 — treat as 'sent' so dev
    # flows still show the notification in the in-app feed.
    log.status = 'failed' if failure and not success else 'sent'
    log.save(update_fields=['status'])
    return log


def notify_transaction_created(user, transaction):
    """Fire a push when a transaction is auto-added from an SMS."""
    try:
        prefs = get_prefs(user)
        if not prefs.enabled:
            return

        amount = transaction.amount
        is_large = amount >= prefs.large_transaction_threshold
        wants_regular = prefs.transaction_alerts
        wants_large = is_large and prefs.large_transaction_alerts
        if not (wants_regular or wants_large):
            return
        if _in_quiet_hours(prefs):
            return

        merchant = (
            transaction.merchant.display_name if transaction.merchant
            else (transaction.merchant_raw or 'Unknown')
        )
        is_expense = transaction.transaction_type == 'expense'
        verb = 'spent' if is_expense else 'received'
        prep = 'at' if is_expense else 'from'
        title = 'Large transaction' if is_large else 'Transaction added'
        body = f"You {verb} ₹{amount} {prep} {merchant}"

        # Everything the expanded notification shows, plus what the inline actions need.
        # Account and date are context the user cannot change from the shade but needs in
        # order to recognise the transaction; need_or_want and the note are the two
        # fields the actions actually edit.
        local_dt = timezone.localtime(transaction.date) if transaction.date else None
        data = {
            'type': 'large_transaction' if is_large else 'transaction',
            'action': 'edit_transaction',
            'transaction_id': transaction.id,
            'amount': str(amount),
            'transaction_type': transaction.transaction_type,
            'merchant': merchant,
            'category': transaction.category.name if transaction.category else '',
            'need_or_want': getattr(transaction, 'need_or_want', '') or '',
            'account': transaction.account.name.split('*')[0].strip() if transaction.account else '',
            'date': local_dt.strftime('%-d %b, %-I:%M %p') if local_dt else '',
        }
        _dispatch(
            user,
            'large_transaction' if is_large else 'transaction',
            title, body, data, transaction=transaction,
        )
    except Exception as e:
        logger.error(f"notify_transaction_created failed: {e}")


def send_test_push(user):
    """Send a test notification to the user's own devices (dev/QA)."""
    return _dispatch(
        user, 'test', 'Traxen test 🔔',
        'If you can see this, push notifications are working.',
        {'type': 'test'},
    )


# ---------------------------------------------------------------- dedup

def _already_sent(user, ntype, key, since):
    """True if this exact alert already went out since `since`.

    Budget and goal alerts are evaluated on every transaction, so without this a single
    afternoon of spending would fire "you're at 80%" a dozen times. The dedup key names
    the *milestone*, not the event, so crossing 80% notifies once and crossing 100%
    still notifies again.
    """
    return NotificationLog.objects.filter(
        user=user, type=ntype, created_at__gte=since, data__dedup_key=key,
    ).exists()


def _fmt(amount):
    """₹ with Indian lakh/crore grouping, no decimals.

    Indian grouping is the last three digits, then pairs: 1,23,456 — not 123,456.
    Notification copy reads better without paise.
    """
    n = int(Decimal(str(amount or 0)).quantize(Decimal('1')))
    sign, digits = ('-' if n < 0 else ''), str(abs(n))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ','.join(groups + [tail])
    return f"₹{sign}{digits}"


# ---------------------------------------------------------------- budget

# Notify as a budget approaches its limit, then again when it is breached. Two rungs
# only — a notification per 10% would train the user to swipe them away unread.
BUDGET_RUNGS = ((100, 'exceeded'), (80, 'approaching'))


def notify_budget_alert(user, budget=None):
    """Check the user's active budgets and alert on a newly-crossed threshold."""
    try:
        prefs = get_prefs(user)
        if not (prefs.enabled and prefs.budget_alerts) or _in_quiet_hours(prefs):
            return

        from transaction.budget_utils import compute_progress, period_bounds
        from transaction.models import Budget

        today = timezone.now().date()
        budgets = [budget] if budget else Budget.objects.filter(
            user=user, is_active=True).filter(
            Q(end_date__gte=today) | Q(end_date__isnull=True))

        for b in budgets:
            progress = compute_progress(b)
            pct = float(progress.get('percentage_used') or 0)
            spent = progress.get('total_spent') or 0
            planned = progress.get('amount') or b.amount
            for rung, label in BUDGET_RUNGS:
                if pct < rung:
                    continue
                # period_bounds returns (start_dt, end_dt, start_date, end_date).
                start, _end_dt, start_date, _end_date = period_bounds(b)
                # The key names the budget PERIOD, so a fresh month alerts again.
                key = f'budget:{b.id}:{start_date}:{rung}'
                if _already_sent(user, 'budget', key, start):
                    break
                if label == 'exceeded':
                    over = Decimal(str(spent)) - Decimal(str(planned))
                    title = f'{b.name} is over budget'
                    body = f'{_fmt(over)} past your {_fmt(planned)} plan.'
                else:
                    left = Decimal(str(planned)) - Decimal(str(spent))
                    days = progress.get('days_left')
                    body = (f'{_fmt(left)} left of {_fmt(planned)}'
                            + (f' with {days} days to go.' if days is not None else '.'))
                    title = f'{b.name} is {int(pct)}% spent'
                _dispatch(user, 'budget', title, body, {
                    'type': 'budget', 'action': 'open_budget',
                    'budget_id': b.id, 'percentage': int(pct), 'dedup_key': key,
                })
                break  # only the highest rung crossed
    except Exception as e:
        logger.error(f'notify_budget_alert failed: {e}')


# ---------------------------------------------------------------- goals

GOAL_MILESTONES = (100, 75, 50, 25)


def notify_goal_update(user, goal=None):
    """Alert when a goal crosses a milestone. Celebrates progress, never nags."""
    try:
        prefs = get_prefs(user)
        if not (prefs.enabled and prefs.goal_alerts) or _in_quiet_hours(prefs):
            return

        from account.goal_models import Goal

        # 'completed' is included deliberately: a goal auto-completes the moment it is
        # fully funded, so filtering it out would silence the one notification the user
        # most wants — the goal being reached.
        goals = [goal] if goal else Goal.objects.filter(
            user=user, status__in=['active', 'paused', 'completed'])

        for g in goals:
            target = Decimal(str(g.target_amount or 0))
            if target <= 0:
                continue
            saved = Decimal(str(g.current_amount or 0))
            pct = float(saved / target * 100)
            for milestone in GOAL_MILESTONES:
                if pct < milestone:
                    continue
                key = f'goal:{g.id}:{milestone}'
                # A milestone is once per goal, ever — not once per period.
                if _already_sent(user, 'goal', key, g.created_at):
                    break
                icon = g.icon or '🎯'
                if milestone == 100:
                    title = f'{icon} {g.name} — done'
                    body = f'You saved the full {_fmt(target)}.'
                else:
                    title = f'{icon} {g.name} is {milestone}% there'
                    body = f'{_fmt(saved)} saved · {_fmt(target - saved)} to go.'
                _dispatch(user, 'goal', title, body, {
                    'type': 'goal', 'action': 'open_goal',
                    'goal_id': g.id, 'milestone': milestone, 'dedup_key': key,
                })
                break
    except Exception as e:
        logger.error(f'notify_goal_update failed: {e}')


# ---------------------------------------------------------------- summaries

def _spend_window(user, start, end):
    """(total, count, top category name, top amount) for a window, transfer-clean."""
    from analytics.services.transfers import AnalyticsScope
    scope = AnalyticsScope(user, start, end)
    total = scope.expense_total()
    count = scope.expense_qs.count()
    top = (scope.expense_qs.values('category__name')
           .annotate(t=Sum('amount')).order_by('-t').first())
    return total, count, (top or {}).get('category__name'), (top or {}).get('t')


def send_daily_summary(user):
    """Evening recap. Silent when there was nothing to report — an empty day is not news."""
    try:
        prefs = get_prefs(user)
        if not (prefs.enabled and prefs.daily_summary) or _in_quiet_hours(prefs):
            return
        now = timezone.localtime()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        total, count, top_cat, top_amt = _spend_window(user, start, now)
        if count == 0:
            return
        title = f'{_fmt(total)} today'
        body = f'{count} transaction{"s" if count != 1 else ""}'
        if top_cat:
            body += f' · most on {top_cat} ({_fmt(top_amt)})'
        _dispatch(user, 'summary', title, body, {
            'type': 'summary', 'period': 'daily', 'action': 'open_analytics',
            'total': str(total), 'count': count,
            'dedup_key': f'daily:{start.date()}',
        })
    except Exception as e:
        logger.error(f'send_daily_summary failed: {e}')


def send_weekly_summary(user):
    """Week in money, compared against the week before — the comparison is the insight."""
    try:
        prefs = get_prefs(user)
        if not (prefs.enabled and prefs.weekly_summary) or _in_quiet_hours(prefs):
            return
        now = timezone.localtime()
        week_start = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        prev_start = week_start - timedelta(days=7)

        total, count, top_cat, top_amt = _spend_window(user, week_start, now)
        prev_total, _, _, _ = _spend_window(user, prev_start, week_start)
        if count == 0:
            return

        title = f'{_fmt(total)} this week'
        delta = Decimal(str(total)) - Decimal(str(prev_total))
        if prev_total and abs(delta) > 0:
            direction = 'more' if delta > 0 else 'less'
            body = f'{_fmt(abs(delta))} {direction} than last week'
        else:
            body = f'{count} transaction{"s" if count != 1 else ""}'
        if top_cat:
            body += f' · {top_cat} led at {_fmt(top_amt)}'
        _dispatch(user, 'summary', title, body, {
            'type': 'summary', 'period': 'weekly', 'action': 'open_analytics',
            'total': str(total), 'previous_total': str(prev_total),
            'dedup_key': f'weekly:{week_start.date()}',
        })
    except Exception as e:
        logger.error(f'send_weekly_summary failed: {e}')
