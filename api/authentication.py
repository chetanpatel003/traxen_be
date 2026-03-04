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
        
        # Debug logging
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🔐 AUTH DEBUG - Full request path: {request.path}")
        logger.info(f"🔐 AUTH DEBUG - Request method: {request.method}")
        logger.info(f"🔐 AUTH DEBUG - All headers: {dict(request.META)}")
        logger.info(f"🔐 AUTH DEBUG - Authorization Header: '{auth_header}'")
        
        if not auth_header:
            # For development: fallback to user_id in query params or body
            # TODO: Remove this in production
            user_id = request.query_params.get('user_id') or request.data.get('user_id')
            logger.info(f"🔐 AUTH DEBUG - No header, checking user_id: {user_id}")
            if user_id:
                try:
                    user = User.objects.get(id=user_id)
                    logger.info(f"🔐 AUTH DEBUG - Found user by ID: {user.username}")
                    return (user, None)
                except User.DoesNotExist:
                    logger.warning(f"🔐 AUTH DEBUG - User ID {user_id} not found")
                    return None
            logger.warning("🔐 AUTH DEBUG - No auth header and no user_id")
            return None
        
        # Extract token from "Token <token>" or "Bearer <token>"
        parts = auth_header.split()
        
        if len(parts) != 2 or parts[0].lower() not in ['token', 'bearer']:
            logger.error(f"🔐 AUTH DEBUG - Invalid header format: {auth_header}")
            raise AuthenticationFailed('Invalid authorization header format. Use: Token <token> or Bearer <token>')
        
        token = parts[1]
        logger.info(f"🔐 AUTH DEBUG - Token extracted: {token[:20]}...")
        
        try:
            # Decode JWT token
            payload = jwt.decode(
                token,
                settings.SECRET_KEY,
                algorithms=['HS256']
            )
            
            user_id = payload.get('user_id')
            if not user_id:
                logger.error("🔐 AUTH DEBUG - No user_id in token payload")
                raise AuthenticationFailed('Token payload invalid')
            
            # Get user from database
            try:
                user = User.objects.get(id=user_id)
                logger.info(f"🔐 AUTH DEBUG - Successfully authenticated user: {user.username}")
            except User.DoesNotExist:
                logger.error(f"🔐 AUTH DEBUG - User {user_id} not found in database")
                raise AuthenticationFailed('User not found')
            
            # Check if token is expired
            exp = payload.get('exp')
            if exp and datetime.utcnow().timestamp() > exp:
                logger.warning("🔐 AUTH DEBUG - Token expired")
                raise AuthenticationFailed('Token has expired')
            
            return (user, token)
            
        except jwt.ExpiredSignatureError:
            logger.warning("🔐 AUTH DEBUG - JWT expired")
            raise AuthenticationFailed('Token has expired')
        except jwt.InvalidTokenError as e:
            logger.error(f"🔐 AUTH DEBUG - Invalid JWT: {str(e)}")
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
