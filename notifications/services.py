"""
High-level notification event helpers.

Each helper checks the user's preferences, writes a NotificationLog, and
dispatches to their active devices via push_service. These NEVER raise to the
caller — a notification failure must never break transaction creation or any
other business logic.
"""
import logging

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

        # Everything the app needs to render inline actions / open the editor.
        data = {
            'type': 'transaction',
            'action': 'edit_transaction',
            'transaction_id': transaction.id,
            'amount': str(amount),
            'transaction_type': transaction.transaction_type,
            'merchant': merchant,
            'category': transaction.category.name if transaction.category else '',
            'need_or_want': getattr(transaction, 'need_or_want', '') or '',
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
