"""
OTP Service using Twilio Verify API
Handles sending and verifying OTP codes for authentication

Features:
- Twilio Verify API integration for production
- Mock mode for development/testing
- Rate limiting to prevent abuse
- Phone number validation (E.164 format)
- Comprehensive error handling
- Detailed logging for monitoring
"""
import os
import re
from datetime import datetime, timedelta
from django.core.cache import cache
from django.conf import settings
import secrets
import logging

logger = logging.getLogger(__name__)

# For development/testing without Twilio
USE_MOCK_OTP = getattr(settings, 'USE_MOCK_OTP', True)
MOCK_OTP_CODE = '123456'  # Fixed code for testing

# Rate limiting configuration
RATE_LIMIT_SEND_MAX = 3  # Max OTP send requests per hour
RATE_LIMIT_SEND_WINDOW = 60  # 1 hour in minutes
RATE_LIMIT_VERIFY_MAX = 5  # Max verification attempts per session
RATE_LIMIT_VERIFY_WINDOW = 10  # 10 minutes in minutes
RATE_LIMIT_RESEND_COOLDOWN = 30  # 30 seconds between resend requests
SUSPICIOUS_ACTIVITY_THRESHOLD = 20  # Block after 20 failed attempts in 24 hours
SUSPICIOUS_ACTIVITY_BLOCK_HOURS = 24  # Block duration

# Phone number validation regex (E.164 format)
E164_PHONE_REGEX = re.compile(r'^\+[1-9]\d{1,14}$')

try:
    from twilio.rest import Client
    from twilio.base.exceptions import TwilioRestException
    TWILIO_AVAILABLE = True
except ImportError:
    TWILIO_AVAILABLE = False
    logger.warning("Twilio not installed. Using mock OTP service.")


class OTPService:
    """
    OTP Service for sending and verifying one-time passwords
    
    Supports:
    - SMS, WhatsApp, Call, and Email channels
    - Rate limiting to prevent abuse
    - Phone number validation (E.164 format)
    - Mock mode for development
    - Comprehensive error handling
    - Detailed logging
    """
    
    def __init__(self):
        self.use_mock = USE_MOCK_OTP or not TWILIO_AVAILABLE
        
        if not self.use_mock:
            self.account_sid = getattr(settings, 'TWILIO_ACCOUNT_SID', None)
            self.auth_token = getattr(settings, 'TWILIO_AUTH_TOKEN', None)
            self.verify_sid = getattr(settings, 'TWILIO_VERIFY_SID', None)
            
            if not all([self.account_sid, self.auth_token, self.verify_sid]):
                logger.warning("Twilio credentials not configured. Using mock OTP.")
                self.use_mock = True
            else:
                try:
                    self.client = Client(self.account_sid, self.auth_token)
                    logger.info("Twilio client initialized successfully")
                except Exception as e:
                    logger.error(f"Failed to initialize Twilio client: {e}")
                    self.use_mock = True
        
        if self.use_mock:
            logger.info("OTP Service running in MOCK mode")
    
    def _validate_phone_number(self, phone_number):
        """
        Validate phone number format (E.164)
        
        Args:
            phone_number (str): Phone number to validate
            
        Returns:
            tuple: (is_valid, error_message)
        """
        if not phone_number:
            return False, "Phone number is required"
        
        if not isinstance(phone_number, str):
            return False, "Phone number must be a string"
        
        # Remove any whitespace
        phone_number = phone_number.strip()
        
        # Check E.164 format
        if not E164_PHONE_REGEX.match(phone_number):
            return False, "Phone number must be in E.164 format (e.g., +919876543210)"
        
        return True, None
    
    def _validate_email(self, email):
        """
        Basic email validation
        
        Args:
            email (str): Email to validate
            
        Returns:
            tuple: (is_valid, error_message)
        """
        if not email:
            return False, "Email is required"
        
        if not isinstance(email, str):
            return False, "Email must be a string"
        
        # Basic email regex
        email_regex = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
        if not email_regex.match(email):
            return False, "Invalid email format"
        
        return True, None
    
    def _get_rate_limit_key(self, identifier, action='send'):
        """Generate cache key for rate limiting"""
        return f"otp_rate_limit:{action}:{identifier}"
    
    def _get_suspicious_activity_key(self, identifier):
        """Generate cache key for suspicious activity tracking"""
        return f"otp_suspicious:{identifier}"
    
    def _get_resend_cooldown_key(self, identifier):
        """Generate cache key for resend cooldown"""
        return f"otp_resend_cooldown:{identifier}"
    
    def _check_suspicious_activity(self, identifier):
        """
        Check if identifier is blocked due to suspicious activity
        
        Returns:
            tuple: (is_blocked, remaining_block_time_seconds)
        """
        key = self._get_suspicious_activity_key(identifier)
        failed_attempts = cache.get(key, 0)
        
        if failed_attempts >= SUSPICIOUS_ACTIVITY_THRESHOLD:
            try:
                ttl = cache.ttl(key)
                if ttl <= 0:
                    ttl = SUSPICIOUS_ACTIVITY_BLOCK_HOURS * 3600
            except AttributeError:
                ttl = SUSPICIOUS_ACTIVITY_BLOCK_HOURS * 3600
            
            logger.warning(f"Suspicious activity detected for {identifier}: {failed_attempts} failed attempts")
            return True, ttl
        
        return False, 0
    
    def _increment_suspicious_activity(self, identifier):
        """Increment suspicious activity counter"""
        key = self._get_suspicious_activity_key(identifier)
        attempts = cache.get(key, 0)
        cache.set(key, attempts + 1, SUSPICIOUS_ACTIVITY_BLOCK_HOURS * 3600)
        
        if attempts + 1 >= SUSPICIOUS_ACTIVITY_THRESHOLD:
            logger.error(f"SECURITY ALERT: Identifier {identifier} blocked due to {attempts + 1} failed attempts")
    
    def _check_resend_cooldown(self, identifier):
        """
        Check if resend cooldown is active
        
        Returns:
            tuple: (can_resend, remaining_cooldown_seconds)
        """
        key = self._get_resend_cooldown_key(identifier)
        if cache.get(key):
            try:
                ttl = cache.ttl(key)
                if ttl <= 0:
                    ttl = RATE_LIMIT_RESEND_COOLDOWN
            except AttributeError:
                ttl = RATE_LIMIT_RESEND_COOLDOWN
            
            return False, ttl
        
        return True, 0
    
    def _set_resend_cooldown(self, identifier):
        """Set resend cooldown"""
        key = self._get_resend_cooldown_key(identifier)
        cache.set(key, True, RATE_LIMIT_RESEND_COOLDOWN)
    
    def _check_rate_limit(self, identifier, action='send', max_attempts=None, window_minutes=None):
        """
        Check if rate limit is exceeded
        
        Args:
            identifier (str): Phone number or email
            action (str): 'send' or 'verify'
            max_attempts (int): Maximum attempts allowed
            window_minutes (int): Time window in minutes
            
        Returns:
            tuple: (allowed, remaining_attempts, retry_after_seconds)
        """
        if max_attempts is None:
            max_attempts = RATE_LIMIT_SEND_MAX if action == 'send' else RATE_LIMIT_VERIFY_MAX
        
        if window_minutes is None:
            window_minutes = RATE_LIMIT_SEND_WINDOW if action == 'send' else RATE_LIMIT_VERIFY_WINDOW
        
        key = self._get_rate_limit_key(identifier, action)
        attempts = cache.get(key, 0)
        
        if attempts >= max_attempts:
            # Get TTL if available (Redis), otherwise use window_minutes
            try:
                ttl = cache.ttl(key)
                if ttl <= 0:
                    ttl = window_minutes * 60
            except AttributeError:
                # LocMemCache doesn't support ttl()
                ttl = window_minutes * 60
            
            logger.warning(f"Rate limit exceeded for {identifier} ({action}): {attempts}/{max_attempts} attempts")
            return False, 0, ttl
        
        return True, max_attempts - attempts, 0
    
    def _increment_rate_limit(self, identifier, action='send', window_minutes=None):
        """
        Increment rate limit counter
        
        Args:
            identifier (str): Phone number or email
            action (str): 'send' or 'verify'
            window_minutes (int): Time window in minutes
        """
        if window_minutes is None:
            window_minutes = RATE_LIMIT_SEND_WINDOW if action == 'send' else RATE_LIMIT_VERIFY_WINDOW
        
        key = self._get_rate_limit_key(identifier, action)
        attempts = cache.get(key, 0)
        new_attempts = attempts + 1
        cache.set(key, new_attempts, window_minutes * 60)
        
        logger.debug(f"Rate limit incremented for {identifier} ({action}): {new_attempts} attempts")
    
    def _generate_mock_otp(self):
        """Generate a 6-digit OTP for mock mode"""
        return MOCK_OTP_CODE
    
    def _store_mock_otp(self, identifier, code):
        """Store OTP in cache for mock verification"""
        key = f"mock_otp:{identifier}"
        data = {
            'code': code,
            'created_at': datetime.now().isoformat(),
            'attempts': 0
        }
        cache.set(key, data, 600)  # 10 minutes expiry
        logger.debug(f"Mock OTP stored for {identifier}")
    
    def _verify_mock_otp(self, identifier, code):
        """Verify OTP from cache in mock mode"""
        key = f"mock_otp:{identifier}"
        data = cache.get(key)
        
        if not data:
            logger.debug(f"Mock OTP not found or expired for {identifier}")
            return False
        
        if data['code'] == code:
            cache.delete(key)  # Delete after successful verification
            logger.debug(f"Mock OTP verified successfully for {identifier}")
            return True
        
        # Increment attempts
        data['attempts'] += 1
        cache.set(key, data, 600)
        logger.debug(f"Mock OTP verification failed for {identifier}: attempt {data['attempts']}")
        return False
    
    def _clear_rate_limits(self, identifier):
        """Clear all rate limits for identifier after successful verification"""
        cache.delete(self._get_rate_limit_key(identifier, 'send'))
        cache.delete(self._get_rate_limit_key(identifier, 'verify'))
        cache.delete(self._get_resend_cooldown_key(identifier))
        logger.debug(f"Rate limits cleared for {identifier}")
    
    def send_otp(self, phone_number=None, email=None, channel='sms'):
        """
        Send OTP to phone number or email
        
        Args:
            phone_number (str): Phone number in E.164 format (e.g., +919876543210)
            email (str): Email address
            channel (str): 'sms', 'whatsapp', 'call', or 'email'
        
        Returns:
            dict: {
                'success': bool,
                'message': str,
                'sid': str (Twilio verification SID),
                'code': str (only in mock mode for testing),
                'expires_in': int (seconds until expiry)
            }
        """
        try:
            identifier = phone_number or email
            
            # Validate identifier
            if not identifier:
                logger.warning("OTP send attempt without identifier")
                return {
                    'success': False,
                    'message': 'Phone number or email is required',
                    'error_code': 'MISSING_IDENTIFIER'
                }
            
            # Validate phone number format if provided
            if phone_number:
                is_valid, error_msg = self._validate_phone_number(phone_number)
                if not is_valid:
                    logger.warning(f"Invalid phone number format: {phone_number}")
                    return {
                        'success': False,
                        'message': error_msg,
                        'error_code': 'INVALID_PHONE_FORMAT'
                    }
            
            # Validate email format if provided
            if email:
                is_valid, error_msg = self._validate_email(email)
                if not is_valid:
                    logger.warning(f"Invalid email format: {email}")
                    return {
                        'success': False,
                        'message': error_msg,
                        'error_code': 'INVALID_EMAIL_FORMAT'
                    }
            
            # Check for suspicious activity
            is_blocked, block_time = self._check_suspicious_activity(identifier)
            if is_blocked:
                logger.error(f"SECURITY: Blocked OTP send for {identifier} due to suspicious activity")
                return {
                    'success': False,
                    'message': f'Account temporarily blocked due to suspicious activity. Try again in {block_time // 3600} hours.',
                    'error_code': 'ACCOUNT_BLOCKED',
                    'retry_after': block_time
                }
            
            # Check rate limit
            allowed, remaining, retry_after = self._check_rate_limit(identifier, 'send')
            if not allowed:
                logger.warning(f"Rate limit exceeded for {identifier} (send)")
                return {
                    'success': False,
                    'message': f'Too many OTP requests. Please try again in {retry_after // 60} minutes.',
                    'error_code': 'RATE_LIMIT_EXCEEDED',
                    'retry_after': retry_after
                }
            
            # Mock mode for development/testing
            if self.use_mock:
                code = self._generate_mock_otp()
                self._store_mock_otp(identifier, code)
                self._increment_rate_limit(identifier, 'send')
                
                logger.info(f"[MOCK OTP] Sent to {identifier}: {code} (channel: {channel})")
                
                return {
                    'success': True,
                    'message': 'OTP sent successfully',
                    'sid': f'mock_sid_{secrets.token_hex(8)}',
                    'code': code,  # Only in mock mode!
                    'expires_in': 600,  # 10 minutes
                    'mock': True
                }
            
            # Real Twilio implementation
            try:
                if email:
                    # Use email channel
                    verification = self.client.verify.v2.services(
                        self.verify_sid
                    ).verifications.create(
                        to=email,
                        channel='email'
                    )
                    logger.info(f"OTP sent to email {email}")
                else:
                    # Use SMS/WhatsApp/Call channel
                    verification = self.client.verify.v2.services(
                        self.verify_sid
                    ).verifications.create(
                        to=phone_number,
                        channel=channel
                    )
                    logger.info(f"OTP sent to {phone_number} via {channel}")
                
                self._increment_rate_limit(identifier, 'send')
                
                return {
                    'success': True,
                    'message': f'OTP sent via {channel}',
                    'sid': verification.sid,
                    'status': verification.status,
                    'expires_in': 600  # 10 minutes
                }
            
            except TwilioRestException as e:
                logger.error(f"Twilio API error sending OTP to {identifier}: {e.code} - {e.msg}")
                
                # Map Twilio error codes to user-friendly messages
                error_messages = {
                    60200: "Invalid phone number format",
                    60203: "Phone number is not a valid mobile number",
                    60205: "SMS is not supported for this phone number",
                    60212: "Too many requests to this phone number",
                    60410: "Verification service not found",
                    60411: "Verification service suspended",
                }
                
                user_message = error_messages.get(e.code, "Failed to send OTP. Please try again.")
                
                return {
                    'success': False,
                    'message': user_message,
                    'error_code': f'TWILIO_{e.code}',
                    'twilio_error': str(e.msg)
                }
            
            except Exception as e:
                logger.error(f"Unexpected error sending OTP to {identifier}: {type(e).__name__} - {str(e)}")
                return {
                    'success': False,
                    'message': 'Failed to send OTP. Please try again.',
                    'error_code': 'UNKNOWN_ERROR'
                }
        
        except Exception as e:
            # Catch-all for any unexpected errors
            logger.critical(f"Critical error in send_otp: {type(e).__name__} - {str(e)}")
            return {
                'success': False,
                'message': 'An unexpected error occurred. Please try again.',
                'error_code': 'CRITICAL_ERROR'
            }
    
    def verify_otp(self, phone_number=None, email=None, code=None):
        """
        Verify OTP code
        
        Args:
            phone_number (str): Phone number in E.164 format
            email (str): Email address
            code (str): OTP code to verify (6 digits)
        
        Returns:
            dict: {
                'success': bool,
                'message': str,
                'valid': bool,
                'remaining_attempts': int
            }
        """
        try:
            identifier = phone_number or email
            
            # Validate inputs
            if not identifier or not code:
                logger.warning("OTP verify attempt without identifier or code")
                return {
                    'success': False,
                    'message': 'Phone/email and code are required',
                    'error_code': 'MISSING_PARAMETERS'
                }
            
            # Validate code format
            if not isinstance(code, str) or len(code) != 6 or not code.isdigit():
                logger.warning(f"Invalid OTP code format for {identifier}")
                return {
                    'success': False,
                    'message': 'OTP code must be 6 digits',
                    'error_code': 'INVALID_CODE_FORMAT'
                }
            
            # Validate phone number format if provided
            if phone_number:
                is_valid, error_msg = self._validate_phone_number(phone_number)
                if not is_valid:
                    logger.warning(f"Invalid phone number format during verify: {phone_number}")
                    return {
                        'success': False,
                        'message': error_msg,
                        'error_code': 'INVALID_PHONE_FORMAT'
                    }
            
            # Check for suspicious activity
            is_blocked, block_time = self._check_suspicious_activity(identifier)
            if is_blocked:
                logger.error(f"SECURITY: Blocked OTP verify for {identifier} due to suspicious activity")
                return {
                    'success': False,
                    'message': f'Account temporarily blocked due to suspicious activity. Try again in {block_time // 3600} hours.',
                    'error_code': 'ACCOUNT_BLOCKED',
                    'retry_after': block_time
                }
            
            # Check verification rate limit
            allowed, remaining, retry_after = self._check_rate_limit(
                identifier, 'verify', max_attempts=RATE_LIMIT_VERIFY_MAX, 
                window_minutes=RATE_LIMIT_VERIFY_WINDOW
            )
            if not allowed:
                logger.warning(f"Verification rate limit exceeded for {identifier}")
                return {
                    'success': False,
                    'message': 'Too many verification attempts. Please request a new OTP.',
                    'error_code': 'VERIFICATION_LIMIT_EXCEEDED',
                    'retry_after': retry_after
                }
            
            # Mock mode for development/testing
            if self.use_mock:
                is_valid = self._verify_mock_otp(identifier, code)
                self._increment_rate_limit(identifier, 'verify', window_minutes=RATE_LIMIT_VERIFY_WINDOW)
                
                if is_valid:
                    logger.info(f"[MOCK OTP] Verified successfully for {identifier}")
                    # Clear rate limits on successful verification
                    self._clear_rate_limits(identifier)
                    
                    return {
                        'success': True,
                        'message': 'OTP verified successfully',
                        'valid': True,
                        'mock': True
                    }
                else:
                    logger.warning(f"[MOCK OTP] Invalid code for {identifier}")
                    # Increment suspicious activity counter
                    self._increment_suspicious_activity(identifier)
                    
                    return {
                        'success': True,
                        'message': 'Invalid OTP code',
                        'valid': False,
                        'remaining_attempts': remaining - 1,
                        'mock': True
                    }
            
            # Real Twilio implementation
            try:
                verification_check = self.client.verify.v2.services(
                    self.verify_sid
                ).verification_checks.create(
                    to=phone_number or email,
                    code=code
                )
                
                self._increment_rate_limit(identifier, 'verify', window_minutes=RATE_LIMIT_VERIFY_WINDOW)
                
                is_valid = verification_check.status == 'approved'
                
                if is_valid:
                    # Clear rate limits on successful verification
                    self._clear_rate_limits(identifier)
                    logger.info(f"OTP verified successfully for {identifier}")
                else:
                    # Increment suspicious activity counter on failure
                    self._increment_suspicious_activity(identifier)
                    logger.warning(f"Invalid OTP for {identifier}: status={verification_check.status}")
                
                return {
                    'success': True,
                    'message': 'OTP verified' if is_valid else 'Invalid OTP code',
                    'valid': is_valid,
                    'status': verification_check.status,
                    'remaining_attempts': remaining - 1
                }
            
            except TwilioRestException as e:
                logger.error(f"Twilio API error verifying OTP for {identifier}: {e.code} - {e.msg}")
                self._increment_rate_limit(identifier, 'verify', window_minutes=RATE_LIMIT_VERIFY_WINDOW)
                self._increment_suspicious_activity(identifier)
                
                # Map Twilio error codes to user-friendly messages
                error_messages = {
                    60200: "Invalid verification code format",
                    60202: "Max verification attempts reached",
                    60203: "Max send attempts reached",
                    60205: "SMS is not supported for this phone number",
                    60410: "Verification not found or expired",
                }
                
                user_message = error_messages.get(e.code, "Failed to verify OTP. Please try again.")
                
                return {
                    'success': False,
                    'message': user_message,
                    'error_code': f'TWILIO_{e.code}',
                    'remaining_attempts': remaining - 1,
                    'twilio_error': str(e.msg)
                }
            
            except Exception as e:
                logger.error(f"Unexpected error verifying OTP for {identifier}: {type(e).__name__} - {str(e)}")
                self._increment_suspicious_activity(identifier)
                
                return {
                    'success': False,
                    'message': 'Failed to verify OTP. Please try again.',
                    'error_code': 'UNKNOWN_ERROR'
                }
        
        except Exception as e:
            # Catch-all for any unexpected errors
            logger.critical(f"Critical error in verify_otp: {type(e).__name__} - {str(e)}")
            return {
                'success': False,
                'message': 'An unexpected error occurred. Please try again.',
                'error_code': 'CRITICAL_ERROR'
            }
    
    def resend_otp(self, phone_number=None, email=None, channel='sms'):
        """
        Resend OTP with cooldown enforcement
        
        Args:
            phone_number (str): Phone number in E.164 format
            email (str): Email address
            channel (str): 'sms', 'whatsapp', 'call', or 'email'
        
        Returns:
            dict: Same as send_otp
        """
        try:
            identifier = phone_number or email
            
            if not identifier:
                logger.warning("OTP resend attempt without identifier")
                return {
                    'success': False,
                    'message': 'Phone number or email is required',
                    'error_code': 'MISSING_IDENTIFIER'
                }
            
            # Check resend cooldown
            can_resend, cooldown = self._check_resend_cooldown(identifier)
            if not can_resend:
                logger.warning(f"Resend cooldown active for {identifier}: {cooldown}s remaining")
                return {
                    'success': False,
                    'message': f'Please wait {cooldown} seconds before requesting another OTP',
                    'error_code': 'RESEND_COOLDOWN_ACTIVE',
                    'retry_after': cooldown
                }
            
            # Send OTP
            result = self.send_otp(phone_number, email, channel)
            
            # Set cooldown if send was successful
            if result['success']:
                self._set_resend_cooldown(identifier)
                result['message'] = 'OTP resent successfully'
                logger.info(f"OTP resent to {identifier} via {channel}")
            
            return result
        
        except Exception as e:
            logger.critical(f"Critical error in resend_otp: {type(e).__name__} - {str(e)}")
            return {
                'success': False,
                'message': 'An unexpected error occurred. Please try again.',
                'error_code': 'CRITICAL_ERROR'
            }


# Singleton instance
otp_service = OTPService()
