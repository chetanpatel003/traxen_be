from rest_framework import serializers

from .models import NotificationPreference, NotificationLog


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreference
        exclude = ['id', 'user']


class NotificationLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationLog
        fields = [
            'id', 'type', 'title', 'body', 'data',
            'transaction', 'status', 'is_read', 'created_at',
        ]
        read_only_fields = fields
