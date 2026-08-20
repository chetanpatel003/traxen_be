from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone
from account.models import UserProfile, Bank
from account.otp_service import otp_service
from .auth_serializers import (
    SignupSerializer, CompleteProfileSerializer,
    UserProfileSerializer, create_user_from_signup_data,
    find_user_by_google_sub, link_google_to_phone,
)
from .authentication import generate_token, generate_refresh_token
from account.google_auth_service import verify_google_id_token, GoogleTokenError
import secrets
import logging

logger = logging.getLogger(__name__)


@api_view(['POST'])
def signup_view(request):
    """
    User registration/signup endpoint with OTP verification
    
    POST /api/auth/signup/
    {
        "email": "user@example.com",  // or
        "phone": "+919876543210",
        "method": "email"  // or "phone"
    }
    
    This endpoint no longer creates the user immediately.
    Instead, it:
    1. Validates the signup data
    2. Stores it temporarily in cache
    3. Sends an OTP
    4. Returns a signup token
    
    The user account is created when OTP is verified via /api/auth/verify-otp/
    """
    serializer = SignupSerializer(data=request.data)
    
    if serializer.is_valid():
        validated_data = serializer.validated_data

        # Store signup data in cache instead of creating user
        signup_token = serializer.store_signup_data(validated_data)

        # Send OTP via SMS (phone-only signup)
        phone_number = validated_data.get('phone')
        otp_result = otp_service.send_otp(
            phone_number=phone_number,
            email=None,
            channel='sms',
        )

        if otp_result['success']:
            response_data = {
                'signup_token': signup_token,
                'message': 'OTP sent successfully. Please verify to complete signup.',
                'method': 'phone',
                'identifier': phone_number
            }
            
            # Include OTP code in mock mode for testing
            if otp_result.get('mock'):
                response_data['code'] = otp_result.get('code')
                response_data['mock'] = True
            
            logger.info(f"Signup initiated for {phone_number or email}, OTP sent")
            return Response(response_data, status=status.HTTP_200_OK)
        else:
            # OTP send failed
            logger.error(f"Failed to send OTP during signup: {otp_result.get('message')}")
            return Response({
                'error': 'Failed to send OTP',
                'message': otp_result.get('message'),
                'error_code': otp_result.get('error_code', 'OTP_SEND_FAILED')
            }, status=status.HTTP_400_BAD_REQUEST)
    
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['DELETE', 'POST'])
@permission_classes([IsAuthenticated])
def delete_account_view(request):
    """
    Permanently delete the authenticated user's account and ALL their data.

    DELETE /api/auth/delete-account/   (Authorization: Token <token>)
    Cascades to the user's transactions, profile, budgets, goals, accounts,
    pending SMS, and any categories they created. This cannot be undone.
    """
    user = request.user
    uid = user.id
    try:
        user.delete()
    except Exception as e:
        logger.error(f"Account deletion failed for user {uid}: {e}")
        return Response(
            {'error': 'Could not delete the account. Please try again.', 'code': 'DELETE_FAILED'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    logger.info(f"Account permanently deleted: user {uid}")
    return Response({'success': True, 'message': 'Your account has been deleted.'})


@api_view(['POST'])
@authentication_classes([])  # No app token yet — the Google ID token IS the credential
@permission_classes([AllowAny])
def google_auth_view(request):
    """
    Google Sign-In. The mobile app performs native Google Sign-In and posts the
    resulting Google ID token here. We verify it, find-or-create the user, and
    return Traxen auth tokens. Handles BOTH sign-up and login (auto-detected).

    POST /api/auth/google/
    { "id_token": "<google-id-token>" }

    Two outcomes (phone is the universal key, so accounts never duplicate):
      • Returning Google user (google_sub already linked) -> log in, tokens returned.
      • First-time Google user -> NO account created yet; responds
        { "requires_phone": true, "email", "name" }. The app then collects +
        OTP-verifies a phone and calls /api/auth/google/link/ to finish.
    """
    token = request.data.get('id_token') or request.data.get('token')

    try:
        claims = verify_google_id_token(token)
    except GoogleTokenError as e:
        logger.warning(f"Google sign-in rejected: {e}")
        return Response(
            {'success': False, 'error': str(e), 'error_code': 'GOOGLE_TOKEN_INVALID'},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    except Exception as e:
        logger.error(f"Google sign-in error: {type(e).__name__} - {e}")
        return Response(
            {'success': False, 'error': 'Could not sign in with Google. Please try again.',
             'error_code': 'GOOGLE_AUTH_ERROR'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user = find_user_by_google_sub(claims['sub'])
    if user is None:
        # First time we've seen this Google account — require a phone to anchor it.
        logger.info(f"Google sign-in new identity ({claims.get('email')}) — requesting phone")
        return Response({
            'success': True,
            'requires_phone': True,
            'email': claims.get('email', ''),
            'name': claims.get('name', ''),
        }, status=status.HTTP_200_OK)

    # Returning Google user — log in.
    profile = UserProfile.objects.get(user=user)
    auth_token = generate_token(user)
    refresh_token = generate_refresh_token(user)
    logger.info(f"Google sign-in ok: user {user.id} (returning)")
    return Response({
        'success': True,
        'requires_phone': False,
        'user_id': user.id,
        'token': auth_token,
        'refresh_token': refresh_token,
        'is_new_user': False,
        'profile_completed': profile.profile_completed,
        'profile': UserProfileSerializer(profile).data,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@authentication_classes([])  # Google ID token + OTP are the credentials
@permission_classes([AllowAny])
def google_link_view(request):
    """
    Finish first-time Google sign-in by anchoring it to an OTP-verified phone.

    POST /api/auth/google/link/
    { "id_token": "<google-id-token>", "phone": "+9198...", "code": "123456" }

    Verifies the Google token AND the phone OTP, then:
      • phone already has an account -> attach Google to it (log in), OR
      • no such phone -> create a new account with phone + email + google linked.
    """
    token = request.data.get('id_token') or request.data.get('token')
    phone = request.data.get('phone')
    code = request.data.get('code')

    if not (token and phone and code):
        return Response(
            {'success': False, 'error': 'id_token, phone and code are required',
             'error_code': 'MISSING_PARAMETERS'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        claims = verify_google_id_token(token)
    except GoogleTokenError as e:
        return Response(
            {'success': False, 'error': str(e), 'error_code': 'GOOGLE_TOKEN_INVALID'},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    otp_result = otp_service.verify_otp(phone_number=phone, code=code)
    if not (otp_result.get('success') and otp_result.get('valid')):
        return Response(
            {'success': False, 'error': otp_result.get('message', 'Invalid OTP'),
             'error_code': 'INVALID_OTP'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user, is_new_user = link_google_to_phone(claims, phone)
    profile = UserProfile.objects.get(user=user)  # fresh (avoid signal reverse-cache staleness)
    auth_token = generate_token(user)
    refresh_token = generate_refresh_token(user)
    logger.info(f"Google linked to phone: user {user.id} (new={is_new_user})")
    return Response({
        'success': True,
        'user_id': user.id,
        'token': auth_token,
        'refresh_token': refresh_token,
        'is_new_user': is_new_user,
        'profile_completed': profile.profile_completed,
        'profile': UserProfileSerializer(profile).data,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@authentication_classes([])  # No authentication required
@permission_classes([AllowAny])  # Allow any user
def complete_profile_view(request):
    """
    Complete user profile endpoint
    
    POST /api/auth/complete-profile/
    {
        "user_id": 1,
        "first_name": "John",
        "last_name": "Doe",
        "date_of_birth": "1990-01-15",
        "occupation": "salaried",
        "annual_income": "5-10",
        "banks": ["HDFC Bank", "SBI"]
    }
    
    Note: This endpoint does not require authentication as it's called during signup.
    The user_id is provided in the request body.
    """
    serializer = CompleteProfileSerializer(data=request.data)
    
    if serializer.is_valid():
        user = serializer.update(None, serializer.validated_data)
        
        # Generate JWT tokens after profile completion
        auth_token = generate_token(user)
        refresh_token = generate_refresh_token(user)
        
        # Return updated profile with tokens
        profile_serializer = UserProfileSerializer(user.profile)
        
        return Response({
            'user_id': user.id,
            'message': 'Profile completed successfully',
            'token': auth_token,
            'refresh_token': refresh_token,
            'profile': profile_serializer.data
        }, status=status.HTTP_200_OK)
    
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
def get_profile_view(request, user_id):
    """
    Get user profile
    
    GET /api/auth/profile/<user_id>/
    """
    try:
        user = User.objects.get(id=user_id)
        
        # Check if profile exists
        try:
            profile_serializer = UserProfileSerializer(user.profile)
            return Response({
                'user_id': user.id,
                'username': user.username,
                'profile': profile_serializer.data
            }, status=status.HTTP_200_OK)
        except UserProfile.DoesNotExist:
            # Profile doesn't exist - return user info without profile
            logger.warning(f"User {user_id} has no profile")
            return Response({
                'error': 'Profile not found',
                'message': 'User exists but profile is incomplete. Please complete profile setup.',
                'user_id': user.id,
                'username': user.username,
                'profile_exists': False
            }, status=status.HTTP_404_NOT_FOUND)
    
    except User.DoesNotExist:
        return Response({
            'error': 'User not found'
        }, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
def login_view(request):
    """
    User login endpoint with OTP verification
    
    POST /api/auth/login/
    {
        "phone": "+919876543210",  // or
        "email": "user@example.com",
        "method": "phone"  // or "email"
    }
    
    This endpoint:
    1. Validates that the user exists
    2. Sends an OTP to the provided phone/email
    3. Returns success response
    
    The user is authenticated when OTP is verified via /api/auth/verify-otp/
    """
    phone = request.data.get('phone')

    # Phone is the only OTP login method (email auth removed; Google has its own path).
    if not phone:
        return Response({
            'error': 'Phone number is required',
            'error_code': 'MISSING_IDENTIFIER'
        }, status=status.HTTP_400_BAD_REQUEST)

    # Check if user exists
    try:
        profile = UserProfile.objects.get(phone_number=phone)
        user = profile.user
        identifier = phone
    except UserProfile.DoesNotExist:
        logger.warning(f"Login attempt with non-existent phone: {phone}")
        return Response({
            'error': 'No account found with this phone number. Please sign up first.',
            'error_code': 'USER_NOT_FOUND'
        }, status=status.HTTP_404_NOT_FOUND)

    # User exists, send OTP via SMS
    otp_result = otp_service.send_otp(
        phone_number=phone,
        email=None,
        channel='sms',
    )
    
    if otp_result['success']:
        response_data = {
            'success': True,
            'message': 'OTP sent successfully. Please verify to complete login.',
            'method': 'phone',
            'identifier': identifier,
            'user_id': user.id
        }
        
        # Include OTP code in mock mode for testing
        if otp_result.get('mock'):
            response_data['code'] = otp_result.get('code')
            response_data['mock'] = True
        
        logger.info(f"Login OTP sent to {identifier} for user {user.id}")
        return Response(response_data, status=status.HTTP_200_OK)
    else:
        # OTP send failed
        logger.error(f"Failed to send OTP during login: {otp_result.get('message')}")
        return Response({
            'success': False,
            'error': 'Failed to send OTP',
            'message': otp_result.get('message'),
            'error_code': otp_result.get('error_code', 'OTP_SEND_FAILED')
        }, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
def verify_code_view(request):
    """
    Verify email/phone verification code
    
    POST /api/auth/verify-code/
    {
        "user_id": 1,
        "code": "123456",
        "method": "email"  // or "phone"
    }
    """
    user_id = request.data.get('user_id')
    code = request.data.get('code')
    method = request.data.get('method')
    
    if not all([user_id, code, method]):
        return Response({
            'error': 'user_id, code, and method are required'
        }, status=status.HTTP_400_BAD_REQUEST)
    
    try:
        user = User.objects.get(id=user_id)
        profile = user.profile
        
        # In a real app, you would verify the code against stored value
        # For now, we'll accept any 6-digit code
        if len(code) == 6 and code.isdigit():
            if method == 'email':
                profile.email_verified = True
            elif method == 'phone':
                profile.phone_verified = True
            profile.save()
            
            return Response({
                'message': 'Verification successful',
                'verified': True
            }, status=status.HTTP_200_OK)
        else:
            return Response({
                'error': 'Invalid verification code'
            }, status=status.HTTP_400_BAD_REQUEST)
    
    except User.DoesNotExist:
        return Response({
            'error': 'User not found'
        }, status=status.HTTP_404_NOT_FOUND)



@api_view(['POST'])
def refresh_token_view(request):
    """
    Refresh access token using refresh token
    
    POST /api/auth/refresh-token/
    {
        "refresh_token": "eyJ0eXAiOiJKV1QiLCJhbGc..."
    }
    
    Response:
    {
        "token": "new_access_token",
        "refresh_token": "new_refresh_token"
    }
    """
    import jwt
    from django.conf import settings
    
    refresh_token = request.data.get('refresh_token')
    
    if not refresh_token:
        return Response({
            'error': 'Refresh token is required'
        }, status=status.HTTP_400_BAD_REQUEST)
    
    try:
        # Decode refresh token
        payload = jwt.decode(
            refresh_token,
            settings.SECRET_KEY,
            algorithms=['HS256']
        )
        
        # Verify it's a refresh token
        if payload.get('type') != 'refresh':
            return Response({
                'error': 'Invalid refresh token'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        user_id = payload.get('user_id')
        if not user_id:
            return Response({
                'error': 'Invalid token payload'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Get user
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response({
                'error': 'User not found'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # Generate new tokens
        new_token = generate_token(user)
        new_refresh_token = generate_refresh_token(user)
        
        return Response({
            'token': new_token,
            'refresh_token': new_refresh_token
        }, status=status.HTTP_200_OK)
        
    except jwt.ExpiredSignatureError:
        return Response({
            'error': 'Refresh token has expired. Please login again.'
        }, status=status.HTTP_401_UNAUTHORIZED)
    except jwt.InvalidTokenError:
        return Response({
            'error': 'Invalid refresh token'
        }, status=status.HTTP_400_BAD_REQUEST)
