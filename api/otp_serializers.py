"""
OTP Serializers for send, verify, and resend operations
"""
from rest_framework import serializers
import re


class SendOTPSerializer(serializers.Serializer):
    """Serializer for sending OTP"""
    phone_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Phone number in E.164 format (e.g., +919876543210)"
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        help_text="Email address for OTP delivery"
    )
    channel = serializers.ChoiceField(
        choices=['sms', 'whatsapp', 'call', 'email'],
        default='sms',
        help_text="Delivery channel for OTP"
    )
    
    def validate(self, data):
        """Validate that either phone_number or email is provided"""
        phone_number = data.get('phone_number', '').strip()
        email = data.get('email', '').strip()
        channel = data.get('channel', 'sms')
        
        # At least one identifier must be provided
        if not phone_number and not email:
            raise serializers.ValidationError({
                "error": "Either phone_number or email is required"
            })
        
        # Validate phone number format if provided
        if phone_number:
            # E.164 format: +[country code][number]
            if not re.match(r'^\+[1-9]\d{1,14}$', phone_number):
                raise serializers.ValidationError({
                    "phone_number": "Phone number must be in E.164 format (e.g., +919876543210)"
                })
        
        # Validate channel compatibility
        if channel == 'email' and not email:
            raise serializers.ValidationError({
                "channel": "Email address is required when channel is 'email'"
            })
        
        if channel in ['sms', 'whatsapp', 'call'] and not phone_number:
            raise serializers.ValidationError({
                "channel": f"Phone number is required when channel is '{channel}'"
            })
        
        return data


class VerifyOTPSerializer(serializers.Serializer):
    """Serializer for verifying OTP"""
    phone_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Phone number in E.164 format"
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        help_text="Email address"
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
        """Validate that either phone_number or email is provided"""
        phone_number = data.get('phone_number', '').strip()
        email = data.get('email', '').strip()
        code = data.get('code', '').strip()
        
        # At least one identifier must be provided
        if not phone_number and not email:
            raise serializers.ValidationError({
                "error": "Either phone_number or email is required"
            })
        
        # Validate phone number format if provided
        if phone_number:
            if not re.match(r'^\+[1-9]\d{1,14}$', phone_number):
                raise serializers.ValidationError({
                    "phone_number": "Phone number must be in E.164 format (e.g., +919876543210)"
                })
        
        # Validate code is numeric
        if not code.isdigit():
            raise serializers.ValidationError({
                "code": "OTP code must contain only digits"
            })
        
        return data


class ResendOTPSerializer(serializers.Serializer):
    """Serializer for resending OTP"""
    phone_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Phone number in E.164 format"
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        help_text="Email address"
    )
    channel = serializers.ChoiceField(
        choices=['sms', 'whatsapp', 'call', 'email'],
        default='sms',
        help_text="Delivery channel for OTP"
    )
    
    def validate(self, data):
        """Validate that either phone_number or email is provided"""
        phone_number = data.get('phone_number', '').strip()
        email = data.get('email', '').strip()
        channel = data.get('channel', 'sms')
        
        # At least one identifier must be provided
        if not phone_number and not email:
            raise serializers.ValidationError({
                "error": "Either phone_number or email is required"
            })
        
        # Validate phone number format if provided
        if phone_number:
            if not re.match(r'^\+[1-9]\d{1,14}$', phone_number):
                raise serializers.ValidationError({
                    "phone_number": "Phone number must be in E.164 format (e.g., +919876543210)"
                })
        
        # Validate channel compatibility
        if channel == 'email' and not email:
            raise serializers.ValidationError({
                "channel": "Email address is required when channel is 'email'"
            })
        
        if channel in ['sms', 'whatsapp', 'call'] and not phone_number:
            raise serializers.ValidationError({
                "channel": f"Phone number is required when channel is '{channel}'"
            })
        
        return data
