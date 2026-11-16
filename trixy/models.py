from django.contrib.auth.models import User
from django.db import models


class TrixyChat(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='trixy_chats')
    title = models.CharField(max_length=120, default='', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'updated_at'], name='trixy_chat_user_upd_idx')]
        ordering = ['-updated_at']


class TrixyMessage(models.Model):
    ROLES = (('user', 'User'), ('assistant', 'Assistant'))
    STATUSES = (('completed', 'Completed'), ('failed', 'Failed'))

    chat = models.ForeignKey(TrixyChat, on_delete=models.CASCADE, related_name='messages')
    role = models.CharField(max_length=10, choices=ROLES)
    content = models.TextField()
    tool_steps = models.JSONField(default=list, blank=True)
    cards = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default='completed')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
