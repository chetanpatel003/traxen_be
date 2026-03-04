"""
Unit tests for OTP Service
Tests all core functionality including send, verify, resend, rate limiting, and mock mode
"""
from django.test import TestCase
from django.core.cache import cache
from django.conf import settings
from unittest.mock import patch, MagicMock
from datetime import datetime, timedelta
import time

from account.otp_service import OTPService, otp_service


class OTPServiceTestCase(TestCase):
    """Test cases for OTP Service"""
    
    def setUp(self):
        """Set up test fixtures"""
        # Clear cache before each test
        cache.clear()
        
        # Create a fresh OTP service instance in mock mode
        self.otp_service = OTPService()
        self.otp_service.use_mock = True
        
        # Test phone numbers
        self.valid_phone = '+919876543210'
        self.valid_phone_2 = '+919876543211'
        self.invalid_phone = '9876543210'
        
        # Test email
        self.valid_email = 'test@example.com'
    
    def tearDown(self):
        """Clean up after each test"""
        cache.clear()
    
    # Test 1: Send OTP Success Scenario
    def test_send_otp_success(self):
        """Test successful OTP send in mock mode"""
        result = self.otp_service.send_otp(phone_number=self.valid_phone, channel='sms')
        
        # Verify response structure
        self.assertTrue(result['success'])
        self.assertIn('message', result)
        self.assertIn('code', result)  # Mock mode returns code
        self.assertEqual(len(result['code']), 6)
        self.assertTrue(result['code'].isdigit())
        self.assertEqual(result['expires_in'], 600)
        self.assertTrue(result.get('mock'))
        
        # Verify code is stored in cache
        cache_key = f"mock_otp:{self.valid_phone}"
        cached_data = cache.get(cache_key)
        self.assertIsNotNone(cached_data)
        self.assertEqual(cached_data['code'], result['code'])
    
    def test_send_otp_with_email(self):
        """Test successful OTP send to email"""
        result = self.otp_service.send_otp(email=self.valid_email, channel='email')
        
        self.assertTrue(result['success'])
        self.assertIn('code', result)
        self.assertEqual(result['expires_in'], 600)
    
    def test_send_otp_missing_identifier(self):
        """Test send OTP without phone or email"""
        result = self.otp_service.send_otp()
        
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'MISSING_IDENTIFIER')
        self.assertIn('required', result['message'].lower())
    
    def test_send_otp_invalid_phone_format(self):
        """Test send OTP with invalid phone format"""
        result = self.otp_service.send_otp(phone_number=self.invalid_phone)
        
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'INVALID_PHONE_FORMAT')
        self.assertIn('E.164', result['message'])
    
    def test_send_otp_invalid_email_format(self):
        """Test send OTP with invalid email format"""
        result = self.otp_service.send_otp(email='invalid-email')
        
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'INVALID_EMAIL_FORMAT')
    
    # Test 2: Send OTP Rate Limiting
    def test_send_otp_rate_limiting(self):
        """Test rate limiting for send OTP"""
        # Send OTP 3 times (should succeed)
        for i in range(3):
            result = self.otp_service.send_otp(phone_number=self.valid_phone)
            self.assertTrue(result['success'], f"Attempt {i+1} should succeed")
        
        # 4th attempt should be rate limited
        result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'RATE_LIMIT_EXCEEDED')
        self.assertIn('retry_after', result)
        self.assertGreater(result['retry_after'], 0)
    
    def test_send_otp_rate_limit_per_phone(self):
        """Test rate limiting is per phone number"""
        # Send OTP 3 times to first phone
        for i in range(3):
            result = self.otp_service.send_otp(phone_number=self.valid_phone)
            self.assertTrue(result['success'])
        
        # Should still be able to send to different phone
        result = self.otp_service.send_otp(phone_number=self.valid_phone_2)
        self.assertTrue(result['success'])
    
    # Test 3: Verify OTP with Correct Code
    def test_verify_otp_correct_code(self):
        """Test OTP verification with correct code"""
        # Send OTP first
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertTrue(send_result['success'])
        code = send_result['code']
        
        # Verify with correct code
        verify_result = self.otp_service.verify_otp(phone_number=self.valid_phone, code=code)
        
        self.assertTrue(verify_result['success'])
        self.assertTrue(verify_result['valid'])
        self.assertIn('verified', verify_result['message'].lower())
        
        # Verify cache is cleared after successful verification
        cache_key = f"mock_otp:{self.valid_phone}"
        cached_data = cache.get(cache_key)
        self.assertIsNone(cached_data)
    
    def test_verify_otp_clears_rate_limits(self):
        """Test that successful verification clears rate limits"""
        # Send OTP and verify
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        code = send_result['code']
        
        verify_result = self.otp_service.verify_otp(phone_number=self.valid_phone, code=code)
        self.assertTrue(verify_result['valid'])
        
        # Rate limits should be cleared, can send again
        send_key = self.otp_service._get_rate_limit_key(self.valid_phone, 'send')
        verify_key = self.otp_service._get_rate_limit_key(self.valid_phone, 'verify')
        
        self.assertIsNone(cache.get(send_key))
        self.assertIsNone(cache.get(verify_key))
    
    # Test 4: Verify OTP with Incorrect Code
    def test_verify_otp_incorrect_code(self):
        """Test OTP verification with incorrect code"""
        # Send OTP first
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertTrue(send_result['success'])
        
        # Verify with wrong code
        verify_result = self.otp_service.verify_otp(phone_number=self.valid_phone, code='000000')
        
        self.assertTrue(verify_result['success'])  # Request succeeds
        self.assertFalse(verify_result['valid'])  # But code is invalid
        self.assertIn('remaining_attempts', verify_result)
    
    def test_verify_otp_invalid_code_format(self):
        """Test verification with invalid code format"""
        # Test with non-6-digit code
        result = self.otp_service.verify_otp(phone_number=self.valid_phone, code='123')
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'INVALID_CODE_FORMAT')
        
        # Test with non-numeric code
        result = self.otp_service.verify_otp(phone_number=self.valid_phone, code='abcdef')
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'INVALID_CODE_FORMAT')
    
    def test_verify_otp_missing_parameters(self):
        """Test verification without required parameters"""
        result = self.otp_service.verify_otp(phone_number=self.valid_phone)
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'MISSING_PARAMETERS')
        
        result = self.otp_service.verify_otp(code='123456')
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'MISSING_PARAMETERS')
    
    def test_verify_otp_rate_limiting(self):
        """Test rate limiting for verify OTP"""
        # Send OTP first
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertTrue(send_result['success'])
        
        # Try to verify 5 times with wrong code (should succeed)
        for i in range(5):
            result = self.otp_service.verify_otp(phone_number=self.valid_phone, code='000000')
            self.assertTrue(result['success'], f"Attempt {i+1} should succeed")
        
        # 6th attempt should be rate limited
        result = self.otp_service.verify_otp(phone_number=self.valid_phone, code='000000')
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'VERIFICATION_LIMIT_EXCEEDED')
    
    # Test 5: Verify OTP with Expired Code
    def test_verify_otp_expired_code(self):
        """Test verification with expired OTP"""
        # Send OTP
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        code = send_result['code']
        
        # Manually expire the OTP by deleting from cache
        cache_key = f"mock_otp:{self.valid_phone}"
        cache.delete(cache_key)
        
        # Try to verify expired code
        verify_result = self.otp_service.verify_otp(phone_number=self.valid_phone, code=code)
        
        # In mock mode, expired code returns invalid
        self.assertTrue(verify_result['success'])
        self.assertFalse(verify_result['valid'])
    
    # Test 6: Resend OTP Cooldown
    def test_resend_otp_cooldown(self):
        """Test resend OTP cooldown enforcement"""
        # First resend should succeed
        result1 = self.otp_service.resend_otp(phone_number=self.valid_phone)
        self.assertTrue(result1['success'])
        
        # Immediate second resend should fail due to cooldown
        result2 = self.otp_service.resend_otp(phone_number=self.valid_phone)
        self.assertFalse(result2['success'])
        self.assertEqual(result2['error_code'], 'RESEND_COOLDOWN_ACTIVE')
        self.assertIn('retry_after', result2)
        self.assertGreater(result2['retry_after'], 0)
    
    def test_resend_otp_after_cooldown(self):
        """Test resend OTP after cooldown expires"""
        # First resend
        result1 = self.otp_service.resend_otp(phone_number=self.valid_phone)
        self.assertTrue(result1['success'])
        
        # Manually clear cooldown
        cooldown_key = self.otp_service._get_resend_cooldown_key(self.valid_phone)
        cache.delete(cooldown_key)
        
        # Second resend should now succeed
        result2 = self.otp_service.resend_otp(phone_number=self.valid_phone)
        self.assertTrue(result2['success'])
    
    def test_resend_otp_missing_identifier(self):
        """Test resend without identifier"""
        result = self.otp_service.resend_otp()
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'MISSING_IDENTIFIER')
    
    # Test 7: Mock Mode Functionality
    def test_mock_mode_enabled(self):
        """Test that mock mode is properly enabled"""
        self.assertTrue(self.otp_service.use_mock)
    
    def test_mock_mode_returns_code(self):
        """Test that mock mode returns OTP code"""
        result = self.otp_service.send_otp(phone_number=self.valid_phone)
        
        self.assertTrue(result['success'])
        self.assertIn('code', result)
        self.assertTrue(result.get('mock'))
    
    def test_mock_mode_verification(self):
        """Test complete mock mode flow"""
        # Send OTP
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertTrue(send_result['success'])
        code = send_result['code']
        
        # Verify OTP
        verify_result = self.otp_service.verify_otp(phone_number=self.valid_phone, code=code)
        self.assertTrue(verify_result['success'])
        self.assertTrue(verify_result['valid'])
        self.assertTrue(verify_result.get('mock'))
    
    def test_mock_otp_storage(self):
        """Test that mock OTP is properly stored in cache"""
        result = self.otp_service.send_otp(phone_number=self.valid_phone)
        code = result['code']
        
        # Check cache
        cache_key = f"mock_otp:{self.valid_phone}"
        cached_data = cache.get(cache_key)
        
        self.assertIsNotNone(cached_data)
        self.assertEqual(cached_data['code'], code)
        self.assertIn('created_at', cached_data)
        self.assertEqual(cached_data['attempts'], 0)
    
    def test_mock_otp_attempts_increment(self):
        """Test that failed verification increments attempts"""
        # Send OTP
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        self.assertTrue(send_result['success'])
        
        # Verify with wrong code
        self.otp_service.verify_otp(phone_number=self.valid_phone, code='000000')
        
        # Check attempts incremented
        cache_key = f"mock_otp:{self.valid_phone}"
        cached_data = cache.get(cache_key)
        self.assertEqual(cached_data['attempts'], 1)
    
    # Additional Tests for Suspicious Activity
    def test_suspicious_activity_detection(self):
        """Test suspicious activity blocking"""
        # Manually set suspicious activity counter to threshold
        key = self.otp_service._get_suspicious_activity_key(self.valid_phone)
        cache.set(key, 20, 24 * 3600)
        
        # Try to send OTP
        result = self.otp_service.send_otp(phone_number=self.valid_phone)
        
        self.assertFalse(result['success'])
        self.assertEqual(result['error_code'], 'ACCOUNT_BLOCKED')
        self.assertIn('retry_after', result)
    
    def test_suspicious_activity_increment(self):
        """Test that failed verifications increment suspicious activity"""
        # Send OTP
        send_result = self.otp_service.send_otp(phone_number=self.valid_phone)
        
        # Verify with wrong code multiple times
        for i in range(3):
            self.otp_service.verify_otp(phone_number=self.valid_phone, code='000000')
        
        # Check suspicious activity counter
        key = self.otp_service._get_suspicious_activity_key(self.valid_phone)
        count = cache.get(key, 0)
        self.assertEqual(count, 3)
    
    # Phone Number Validation Tests
    def test_phone_validation_e164_format(self):
        """Test E.164 phone number validation"""
        valid_phones = [
            '+919876543210',
            '+14155552671',
            '+442071234567',
            '+861234567890'
        ]
        
        for phone in valid_phones:
            is_valid, error = self.otp_service._validate_phone_number(phone)
            self.assertTrue(is_valid, f"{phone} should be valid")
            self.assertIsNone(error)
    
    def test_phone_validation_invalid_formats(self):
        """Test invalid phone number formats"""
        invalid_phones = [
            '9876543210',  # Missing +
            '+91 98765 43210',  # Spaces
            'invalid',  # Not a number
            '',  # Empty
            '+0123456789',  # Starts with 0
        ]
        
        for phone in invalid_phones:
            is_valid, error = self.otp_service._validate_phone_number(phone)
            self.assertFalse(is_valid, f"{phone} should be invalid")
            self.assertIsNotNone(error)
    
    def test_phone_validation_none(self):
        """Test phone validation with None"""
        is_valid, error = self.otp_service._validate_phone_number(None)
        self.assertFalse(is_valid)
        self.assertIsNotNone(error)
    
    # Email Validation Tests
    def test_email_validation_valid(self):
        """Test valid email formats"""
        valid_emails = [
            'test@example.com',
            'user.name@example.co.uk',
            'user+tag@example.com'
        ]
        
        for email in valid_emails:
            is_valid, error = self.otp_service._validate_email(email)
            self.assertTrue(is_valid, f"{email} should be valid")
            self.assertIsNone(error)
    
    def test_email_validation_invalid(self):
        """Test invalid email formats"""
        invalid_emails = [
            'invalid',
            '@example.com',
            'user@',
            '',
        ]
        
        for email in invalid_emails:
            is_valid, error = self.otp_service._validate_email(email)
            self.assertFalse(is_valid, f"{email} should be invalid")
            self.assertIsNotNone(error)
