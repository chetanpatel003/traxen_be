"""
Push-notification models: device registration, per-user preferences, and a
delivery log that doubles as an in-app notification center.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import models


class DeviceToken(models.Model):
    """An FCM registration token for one of a user's devices."""
    PLATFORM_CHOICES = (('android', 'Android'), ('ios', 'iOS'), ('web', 'Web'))

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='device_tokens')
    token = models.CharField(max_length=512, unique=True, db_index=True, help_text="FCM registration token")
    platform = models.CharField(max_length=10, choices=PLATFORM_CHOICES, default='android')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'is_active'])]

    def __str__(self):
        return f"{self.user_id}:{self.platform}:{self.token[:12]}…"


class NotificationPreference(models.Model):
    """Per-user switches controlling which pushes get sent."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='notification_preference')

    enabled = models.BooleanField(default=True, help_text="Master on/off switch")
    transaction_alerts = models.BooleanField(default=True, help_text="Push on every auto-added transaction")
    large_transaction_alerts = models.BooleanField(default=True)
    large_transaction_threshold = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('5000.00'))
    budget_alerts = models.BooleanField(default=True)
    goal_alerts = models.BooleanField(default=True)
    daily_summary = models.BooleanField(default=False)
    weekly_summary = models.BooleanField(default=True)

    quiet_hours_enabled = models.BooleanField(default=False)
    quiet_hours_start = models.TimeField(null=True, blank=True)
    quiet_hours_end = models.TimeField(null=True, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"prefs<{self.user_id}>"


class NotificationLog(models.Model):
    """A record of every notification we tried to deliver (also the in-app feed)."""
    TYPE_CHOICES = (
        ('transaction', 'Transaction'),
        ('large_transaction', 'Large transaction'),
        ('budget', 'Budget'),
        ('goal', 'Goal'),
        ('summary', 'Summary'),
        ('system', 'System'),
        ('test', 'Test'),
    )
    STATUS_CHOICES = (
        ('queued', 'Queued'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('skipped', 'Skipped'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    type = models.CharField(max_length=24, choices=TYPE_CHOICES, default='system')
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True, help_text="Deep-link payload delivered to the client")
    transaction = models.ForeignKey(
        'transaction.Transaction', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='notifications',
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='queued')
    error = models.TextField(blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['user', 'is_read']),
        ]

    def __str__(self):
        return f"{self.type}:{self.title[:24]}"
