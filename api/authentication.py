"""
Custom Authentication Module
Handles token-based authentication and user extraction from requests
"""

from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from django.contrib.auth.models import User
import jwt
from django.conf import settings
from datetime import datetime, timedelta


class SimpleTokenAuthentication(BaseAuthentication):
    """
    Simple token-based authentication.
    Clients should authenticate by passing the token in the Authorization header.
    
    Authorization: Bearer <token>
    """
    
    def authenticate(self, request):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')

        if not auth_header:
            # DEV-ONLY fallback: accept ?user_id= / body user_id when there is no
            # Authorization header. Gated behind DEBUG so PRODUCTION never grants
            # unauthenticated access by user_id (which would expose every user's data).
            if settings.DEBUG:
                user_id = request.query_params.get('user_id') or request.data.get('user_id')
                if user_id:
                    try:
                        return (User.objects.get(id=user_id), None)
                    except User.DoesNotExist:
                        return None
            return None

        # Extract token from "Token <token>" or "Bearer <token>"
        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() not in ['token', 'bearer']:
            raise AuthenticationFailed('Invalid authorization header format. Use: Token <token> or Bearer <token>')

        token = parts[1]
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])

            user_id = payload.get('user_id')
            if not user_id:
                raise AuthenticationFailed('Token payload invalid')

            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                raise AuthenticationFailed('User not found')

            exp = payload.get('exp')
            if exp and datetime.utcnow().timestamp() > exp:
                raise AuthenticationFailed('Token has expired')

            return (user, token)

        except jwt.ExpiredSignatureError:
            raise AuthenticationFailed('Token has expired')
        except jwt.InvalidTokenError:
            raise AuthenticationFailed('Invalid token')
    
    def authenticate_header(self, request):
        return 'Bearer'


def generate_token(user):
    """
    Generate JWT token for a user
    """
    payload = {
        'user_id': user.id,
        'username': user.username,
        'exp': datetime.utcnow() + timedelta(days=30),  # Token expires in 30 days
        'iat': datetime.utcnow()
    }
    
    token = jwt.encode(
        payload,
        settings.SECRET_KEY,
        algorithm='HS256'
    )
    
    return token


def generate_refresh_token(user):
    """
    Generate refresh token for a user (longer expiry)
    """
    payload = {
        'user_id': user.id,
        'type': 'refresh',
        'exp': datetime.utcnow() + timedelta(days=90),  # Refresh token expires in 90 days
        'iat': datetime.utcnow()
    }
    
    token = jwt.encode(
        payload,
        settings.SECRET_KEY,
        algorithm='HS256'
    )
    
    return token
