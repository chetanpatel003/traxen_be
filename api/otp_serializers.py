"""
OTP Serializers for send, verify, and resend operations.

Phone-only (email OTP was removed). Channels are limited to phone-based delivery.
"""
from rest_framework import serializers
import re

E164 = re.compile(r'^\+[1-9]\d{1,14}$')


def _validate_phone(phone_number):
    phone_number = (phone_number or '').strip()
    if not phone_number:
        raise serializers.ValidationError({
            "phone_number": "Phone number is required"
        })
    if not E164.match(phone_number):
        raise serializers.ValidationError({
            "phone_number": "Phone number must be in E.164 format (e.g., +919876543210)"
        })
    return phone_number


class SendOTPSerializer(serializers.Serializer):
    """Serializer for sending OTP (phone only)."""
    phone_number = serializers.CharField(
        max_length=20,
        help_text="Phone number in E.164 format (e.g., +919876543210)"
    )
    channel = serializers.ChoiceField(
        choices=['sms', 'whatsapp', 'call'],
        default='sms',
        help_text="Delivery channel for OTP"
    )

    def validate(self, data):
        data['phone_number'] = _validate_phone(data.get('phone_number'))
        return data


class VerifyOTPSerializer(serializers.Serializer):
    """Serializer for verifying OTP (phone only)."""
    phone_number = serializers.CharField(
        max_length=20,
        help_text="Phone number in E.164 format"
    )
    code = serializers.CharField(
        max_length=6,
        min_length=6,
        help_text="6-digit OTP code"
    )
    user_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="User ID for linking verification to existing user"
    )
    signup_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Signup token for creating user account after OTP verification"
    )

    def validate(self, data):
        data['phone_number'] = _validate_phone(data.get('phone_number'))
        code = (data.get('code') or '').strip()
        if not code.isdigit():
            raise serializers.ValidationError({
                "code": "OTP code must contain only digits"
            })
        data['code'] = code
        return data


class ResendOTPSerializer(serializers.Serializer):
    """Serializer for resending OTP (phone only)."""
    phone_number = serializers.CharField(
        max_length=20,
        help_text="Phone number in E.164 format"
    )
    channel = serializers.ChoiceField(
        choices=['sms', 'whatsapp', 'call'],
        default='sms',
        help_text="Delivery channel for OTP"
    )

    def validate(self, data):
        data['phone_number'] = _validate_phone(data.get('phone_number'))
        return data
