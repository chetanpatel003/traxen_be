"""
OTP API Views for send, verify, and resend operations
"""
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone
from account.models import UserProfile
from account.otp_service import otp_service
from .otp_serializers import SendOTPSerializer, VerifyOTPSerializer, ResendOTPSerializer
from .authentication import generate_token, generate_refresh_token
import secrets
import logging

logger = logging.getLogger(__name__)


@api_view(['POST'])
def send_otp_view(request):
    """
    Send OTP to phone number or email
    
    POST /api/auth/send-otp/
    {
        "phone_number": "+919876543210",  // or
        "email": "user@example.com",
        "channel": "sms"  // optional: sms, whatsapp, call, email
    }
    
    Response:
    {
        "success": true,
        "message": "OTP sent successfully",
        "expires_in": 600,
        "code": "123456"  // Only in mock mode
    }
    """
    serializer = SendOTPSerializer(data=request.data)
    
    if not serializer.is_valid():
        return Response(
            {
                'success': False,
                'message': 'Validation error',
                'errors': serializer.errors
            },
            status=status.HTTP_400_BAD_REQUEST
        )
    
    validated_data = serializer.validated_data
    phone_number = validated_data.get('phone_number')
    email = validated_data.get('email')
    channel = validated_data.get('channel', 'sms')
    
    # Call OTP service
    result = otp_service.send_otp(
        phone_number=phone_number,
        email=email,
        channel=channel
    )
    
    if result['success']:
        response_data = {
            'success': True,
            'message': result['message'],
            'expires_in': 600,  # 10 minutes
        }
        
        # Include code only in mock mode for testing
        if result.get('mock'):
            response_data['code'] = result.get('code')
            response_data['mock'] = True
        
        logger.info(f"OTP sent successfully to {phone_number or email}")
        return Response(response_data, status=status.HTTP_200_OK)
    else:
        # Handle rate limiting
        if result.get('error_code') == 'RATE_LIMIT_EXCEEDED':
            return Response(
                {
                    'success': False,
                    'message': result['message'],
                    'error_code': result['error_code'],
                    'retry_after': result.get('retry_after', 0)
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        
        # Handle other errors
        logger.error(f"Failed to send OTP: {result.get('message')}")
        return Response(
            {
                'success': False,
                'message': result['message'],
                'error_code': result.get('error_code', 'UNKNOWN_ERROR')
            },
            status=status.HTTP_400_BAD_REQUEST
        )


@api_view(['POST'])
def verify_otp_view(request):
    """
    Verify OTP code and create user account if signup flow
    
    POST /api/auth/verify-otp/
    {
        "phone_number": "+919876543210",  // or
        "email": "user@example.com",
        "code": "123456",
        "signup_token": "abc123..."  // optional, for signup flow
    }
    
    Response for signup flow:
    {
        "success": true,
        "valid": true,
        "message": "OTP verified successfully",
        "user_id": 1,
        "token": "auth_token_here",
        "profile_completed": false
    }
    
    Response for login flow:
    {
        "success": true,
        "valid": true,
        "message": "OTP verified successfully",
        "user_id": 1,
        "token": "auth_token_here"
    }
    """
    serializer = VerifyOTPSerializer(data=request.data)
    
    if not serializer.is_valid():
        return Response(
            {
                'success': False,
                'message': 'Validation error',
                'errors': serializer.errors
            },
            status=status.HTTP_400_BAD_REQUEST
        )
    
    validated_data = serializer.validated_data
    phone_number = validated_data.get('phone_number')
    email = validated_data.get('email')
    code = validated_data.get('code')
    signup_token = validated_data.get('signup_token')
    
    # Call OTP service to verify the code
    result = otp_service.verify_otp(
        phone_number=phone_number,
        email=email,
        code=code
    )
    
    if result['success']:
        is_valid = result.get('valid', False)
        
        if is_valid:
            # OTP is valid - now handle signup or login flow
            identifier = phone_number or email
            user = None
            is_signup = False
            
            # Check if this is a signup flow
            if signup_token:
                # Retrieve signup data from cache
                cache_key = f"signup_data:{signup_token}"
                signup_data = cache.get(cache_key)
                
                if signup_data:
                    # Create user account from cached signup data
                    from .auth_serializers import create_user_from_signup_data
                    user = create_user_from_signup_data(signup_data)
                    is_signup = True
                    
                    # Clear the cached signup data
                    cache.delete(cache_key)
                    identifier_key = f"signup_token:{identifier}"
                    cache.delete(identifier_key)
                    
                    logger.info(f"User account created for {identifier} after OTP verification")
                else:
                    # Signup token expired or invalid
                    logger.warning(f"Signup token expired or invalid for {identifier}")
                    return Response(
                        {
                            'success': False,
                            'message': 'Signup session expired. Please start signup again.',
                            'error_code': 'SIGNUP_SESSION_EXPIRED'
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                # Login flow - find existing user
                if phone_number:
                    try:
                        profile = UserProfile.objects.get(phone_number=phone_number)
                        user = profile.user
                        
                        # Update phone verification status
                        if not profile.phone_verified:
                            profile.phone_verified = True
                            profile.phone_verified_at = timezone.now()
                            profile.save()
                            logger.info(f"Phone verified for existing user {user.id}")
                    except UserProfile.DoesNotExist:
                        logger.warning(f"No user found with phone number {phone_number}")
                        return Response(
                            {
                                'success': False,
                                'message': 'No account found with this phone number. Please sign up first.',
                                'error_code': 'USER_NOT_FOUND'
                            },
                            status=status.HTTP_404_NOT_FOUND
                        )
                elif email:
                    try:
                        user = User.objects.get(email=email)
                        
                        # Update email verification status
                        profile = user.profile
                        if not profile.email_verified:
                            profile.email_verified = True
                            profile.save()
                            logger.info(f"Email verified for existing user {user.id}")
                    except User.DoesNotExist:
                        logger.warning(f"No user found with email {email}")
                        return Response(
                            {
                                'success': False,
                                'message': 'No account found with this email. Please sign up first.',
                                'error_code': 'USER_NOT_FOUND'
                            },
                            status=status.HTTP_404_NOT_FOUND
                        )
            
            # Generate JWT authentication tokens
            auth_token = generate_token(user)
            refresh_token = generate_refresh_token(user)
            
            response_data = {
                'success': True,
                'valid': True,
                'message': 'OTP verified successfully',
                'user_id': user.id,
                'token': auth_token,
                'refresh_token': refresh_token
            }
            
            # Include profile completion status for signup flow
            if is_signup:
                response_data['profile_completed'] = user.profile.profile_completed
            
            # Include mock flag if in mock mode
            if result.get('mock'):
                response_data['mock'] = True
            
            logger.info(f"OTP verified successfully for user {user.id}")
            return Response(response_data, status=status.HTTP_200_OK)
        else:
            # Invalid code but not an error
            logger.warning(f"Invalid OTP code for {phone_number or email}")
            return Response(
                {
                    'success': True,
                    'valid': False,
                    'message': result['message'],
                    'remaining_attempts': result.get('remaining_attempts', 0)
                },
                status=status.HTTP_200_OK
            )
    else:
        # Handle verification rate limiting
        if result.get('error_code') == 'VERIFICATION_LIMIT_EXCEEDED':
            return Response(
                {
                    'success': False,
                    'message': result['message'],
                    'error_code': result['error_code'],
                    'retry_after': result.get('retry_after', 0)
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        
        # Handle other errors
        logger.error(f"Failed to verify OTP: {result.get('message')}")
        return Response(
            {
                'success': False,
                'message': result['message'],
                'error_code': result.get('error_code', 'UNKNOWN_ERROR'),
                'remaining_attempts': result.get('remaining_attempts', 0)
            },
            status=status.HTTP_400_BAD_REQUEST
        )


@api_view(['POST'])
def resend_otp_view(request):
    """
    Resend OTP to phone number or email
    
    POST /api/auth/resend-otp/
    {
        "phone_number": "+919876543210",  // or
        "email": "user@example.com",
        "channel": "sms"  // optional: sms, whatsapp, call, email
    }
    
    Response:
    {
        "success": true,
        "message": "OTP resent successfully",
        "expires_in": 600,
        "code": "123456"  // Only in mock mode
    }
    """
    serializer = ResendOTPSerializer(data=request.data)
    
    if not serializer.is_valid():
        return Response(
            {
                'success': False,
                'message': 'Validation error',
                'errors': serializer.errors
            },
            status=status.HTTP_400_BAD_REQUEST
        )
    
    validated_data = serializer.validated_data
    phone_number = validated_data.get('phone_number')
    email = validated_data.get('email')
    channel = validated_data.get('channel', 'sms')
    
    # Check resend cooldown (30 seconds)
    identifier = phone_number or email
    cooldown_key = f"otp_resend_cooldown:{identifier}"
    
    cooldown_data = cache.get(cooldown_key)
    if cooldown_data:
        # Get TTL if available (Redis), otherwise use default
        try:
            ttl = cache.ttl(cooldown_key)
        except AttributeError:
            # LocMemCache doesn't support ttl(), use default
            ttl = 30
        
        return Response(
            {
                'success': False,
                'message': f'Please wait {ttl} seconds before requesting another OTP',
                'error_code': 'RESEND_COOLDOWN',
                'retry_after': ttl
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS
        )
    
    # Call OTP service
    result = otp_service.resend_otp(
        phone_number=phone_number,
        email=email,
        channel=channel
    )
    
    if result['success']:
        # Set cooldown (30 seconds)
        cache.set(cooldown_key, True, 30)
        
        response_data = {
            'success': True,
            'message': result['message'],
            'expires_in': 600,  # 10 minutes
        }
        
        # Include code only in mock mode for testing
        if result.get('mock'):
            response_data['code'] = result.get('code')
            response_data['mock'] = True
        
        logger.info(f"OTP resent successfully to {phone_number or email}")
        return Response(response_data, status=status.HTTP_200_OK)
    else:
        # Handle rate limiting
        if result.get('error_code') == 'RATE_LIMIT_EXCEEDED':
            return Response(
                {
                    'success': False,
                    'message': result['message'],
                    'error_code': result['error_code'],
                    'retry_after': result.get('retry_after', 0)
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        
        # Handle other errors
        logger.error(f"Failed to resend OTP: {result.get('message')}")
        return Response(
            {
                'success': False,
                'message': result['message'],
                'error_code': result.get('error_code', 'UNKNOWN_ERROR')
            },
            status=status.HTTP_400_BAD_REQUEST
        )
