"""
Integration tests for OTP API endpoints
Tests complete flows including signup and login with OTP verification
"""
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse
from account.models import UserProfile, Bank
from account.otp_service import otp_service
import json


class OTPEndpointIntegrationTests(TestCase):
    """Integration tests for OTP endpoints"""
    
    def setUp(self):
        """Set up test fixtures"""
        # Clear cache before each test
        cache.clear()
        
        # Create test client
        self.client = Client()
        
        # Test data
        self.valid_phone = '+919876543210'
        self.valid_phone_2 = '+919876543211'
        self.valid_email = 'test@example.com'
        
        # Ensure OTP service is in mock mode
        otp_service.use_mock = True
        
        # Create a test user for login tests
        self.existing_user = User.objects.create_user(
            username='testuser',
            email='existing@example.com'
        )
        self.existing_profile = UserProfile.objects.get(user=self.existing_user)
        self.existing_profile.phone_number = '+919876543299'
        self.existing_profile.save()
        
        # Create test banks
        Bank.objects.create(name='HDFC Bank', code='HDFC', is_active=True)
        Bank.objects.create(name='SBI', code='SBI', is_active=True)
    
    def tearDown(self):
        """Clean up after each test"""
        cache.clear()
    
    # Test 1: Send OTP API endpoint
    def test_send_otp_endpoint_success(self):
        """Test send OTP endpoint with valid phone number"""
        url = reverse('send-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertIn('message', response.json())
        self.assertEqual(response.json()['expires_in'], 600)
        
        # Mock mode should return code
        self.assertIn('code', response.json())
        self.assertEqual(len(response.json()['code']), 6)
    
    def test_send_otp_endpoint_with_email(self):
        """Test send OTP endpoint with email"""
        url = reverse('send-otp')
        data = {
            'email': self.valid_email,
            'channel': 'email'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
    
    def test_send_otp_endpoint_missing_identifier(self):
        """Test send OTP without phone or email"""
        url = reverse('send-otp')
        data = {'channel': 'sms'}
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
    
    def test_send_otp_endpoint_invalid_phone_format(self):
        """Test send OTP with invalid phone format"""
        url = reverse('send-otp')
        data = {
            'phone_number': '9876543210',  # Missing +
            'channel': 'sms'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
    
    def test_send_otp_endpoint_rate_limiting(self):
        """Test rate limiting on send OTP endpoint"""
        url = reverse('send-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        # Send OTP 3 times (should succeed)
        for i in range(3):
            response = self.client.post(
                url,
                data=json.dumps(data),
                content_type='application/json'
            )
            self.assertEqual(response.status_code, 200, f"Attempt {i+1} should succeed")
        
        # 4th attempt should be rate limited
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 429)
        self.assertFalse(response.json()['success'])
        self.assertEqual(response.json()['error_code'], 'RATE_LIMIT_EXCEEDED')
        self.assertIn('retry_after', response.json())
    
    # Test 2: Verify OTP API endpoint
    def test_verify_otp_endpoint_success(self):
        """Test verify OTP endpoint with correct code for existing user"""
        # Use existing user's phone for login flow
        phone = self.existing_profile.phone_number
        
        # First send OTP
        send_url = reverse('send-otp')
        send_data = {
            'phone_number': phone,
            'channel': 'sms'
        }
        send_response = self.client.post(
            send_url,
            data=json.dumps(send_data),
            content_type='application/json'
        )
        code = send_response.json()['code']
        
        # Now verify OTP (login flow)
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': phone,
            'code': code
        }
        
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertTrue(response.json()['valid'])
        self.assertEqual(response.json()['user_id'], self.existing_user.id)
    
    def test_verify_otp_endpoint_incorrect_code(self):
        """Test verify OTP with incorrect code"""
        # First send OTP
        send_url = reverse('send-otp')
        send_data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        self.client.post(
            send_url,
            data=json.dumps(send_data),
            content_type='application/json'
        )
        
        # Verify with wrong code
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': self.valid_phone,
            'code': '000000'
        }
        
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertFalse(response.json()['valid'])
        self.assertIn('remaining_attempts', response.json())
    
    def test_verify_otp_endpoint_invalid_code_format(self):
        """Test verify OTP with invalid code format"""
        verify_url = reverse('verify-otp')
        
        # Test with non-6-digit code
        verify_data = {
            'phone_number': self.valid_phone,
            'code': '123'
        }
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
        
        # Test with non-numeric code
        verify_data = {
            'phone_number': self.valid_phone,
            'code': 'abcdef'
        }
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
    
    def test_verify_otp_endpoint_missing_parameters(self):
        """Test verify OTP without required parameters"""
        verify_url = reverse('verify-otp')
        
        # Missing code
        verify_data = {'phone_number': self.valid_phone}
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
        
        # Missing phone/email
        verify_data = {'code': '123456'}
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
    
    def test_verify_otp_endpoint_rate_limiting(self):
        """Test rate limiting on verify OTP endpoint"""
        # First send OTP
        send_url = reverse('send-otp')
        send_data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        self.client.post(
            send_url,
            data=json.dumps(send_data),
            content_type='application/json'
        )
        
        # Try to verify 5 times with wrong code (should succeed)
        verify_url = reverse('verify-otp')
        for i in range(5):
            verify_data = {
                'phone_number': self.valid_phone,
                'code': '000000'
            }
            response = self.client.post(
                verify_url,
                data=json.dumps(verify_data),
                content_type='application/json'
            )
            self.assertEqual(response.status_code, 200, f"Attempt {i+1} should succeed")
        
        # 6th attempt should be rate limited
        verify_data = {
            'phone_number': self.valid_phone,
            'code': '000000'
        }
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 429)
        self.assertFalse(response.json()['success'])
        self.assertEqual(response.json()['error_code'], 'VERIFICATION_LIMIT_EXCEEDED')
    
    # Test 3: Resend OTP API endpoint
    def test_resend_otp_endpoint_success(self):
        """Test resend OTP endpoint"""
        url = reverse('resend-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertIn('code', response.json())  # Mock mode
    
    def test_resend_otp_endpoint_cooldown(self):
        """Test resend OTP cooldown enforcement"""
        url = reverse('resend-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        # First resend should succeed
        response1 = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        self.assertEqual(response1.status_code, 200)
        
        # Immediate second resend should fail due to cooldown
        response2 = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response2.status_code, 429)
        self.assertFalse(response2.json()['success'])
        self.assertEqual(response2.json()['error_code'], 'RESEND_COOLDOWN')
        self.assertIn('retry_after', response2.json())
    
    def test_resend_otp_endpoint_missing_identifier(self):
        """Test resend OTP without identifier"""
        url = reverse('resend-otp')
        data = {'channel': 'sms'}
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
    
    # Test 4: Complete signup flow with OTP
    def test_complete_signup_flow_with_otp(self):
        """Test complete signup flow from registration to OTP verification"""
        # Step 1: Initiate signup
        signup_url = reverse('signup')
        signup_data = {
            'phone': self.valid_phone,
            'method': 'phone'
        }
        
        signup_response = self.client.post(
            signup_url,
            data=json.dumps(signup_data),
            content_type='application/json'
        )
        
        self.assertEqual(signup_response.status_code, 200)
        self.assertIn('signup_token', signup_response.json())
        self.assertIn('code', signup_response.json())  # Mock mode
        
        signup_token = signup_response.json()['signup_token']
        code = signup_response.json()['code']
        
        # Step 2: Verify OTP to complete signup
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': self.valid_phone,
            'code': code,
            'signup_token': signup_token
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 200)
        self.assertTrue(verify_response.json()['success'])
        self.assertTrue(verify_response.json()['valid'])
        self.assertIn('user_id', verify_response.json())
        self.assertIn('token', verify_response.json())
        self.assertIn('profile_completed', verify_response.json())
        
        # Verify user was created
        user_id = verify_response.json()['user_id']
        user = User.objects.get(id=user_id)
        self.assertIsNotNone(user)
        
        # Verify profile was created
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone_number, self.valid_phone)
        self.assertTrue(profile.phone_verified)
    
    def test_signup_flow_with_email(self):
        """Test signup flow with email instead of phone"""
        # Step 1: Initiate signup
        signup_url = reverse('signup')
        signup_data = {
            'email': self.valid_email,
            'method': 'email'
        }
        
        signup_response = self.client.post(
            signup_url,
            data=json.dumps(signup_data),
            content_type='application/json'
        )
        
        self.assertEqual(signup_response.status_code, 200)
        self.assertIn('signup_token', signup_response.json())
        
        signup_token = signup_response.json()['signup_token']
        code = signup_response.json()['code']
        
        # Step 2: Verify OTP
        verify_url = reverse('verify-otp')
        verify_data = {
            'email': self.valid_email,
            'code': code,
            'signup_token': signup_token
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 200)
        self.assertTrue(verify_response.json()['valid'])
        
        # Verify user was created with email
        user_id = verify_response.json()['user_id']
        user = User.objects.get(id=user_id)
        self.assertEqual(user.email, self.valid_email)
    
    def test_signup_flow_expired_token(self):
        """Test signup flow with expired signup token"""
        # Step 1: Initiate signup
        signup_url = reverse('signup')
        signup_data = {
            'phone': self.valid_phone,
            'method': 'phone'
        }
        
        signup_response = self.client.post(
            signup_url,
            data=json.dumps(signup_data),
            content_type='application/json'
        )
        
        signup_token = signup_response.json()['signup_token']
        code = signup_response.json()['code']
        
        # Manually delete signup data from cache to simulate expiration
        cache_key = f"signup_data:{signup_token}"
        cache.delete(cache_key)
        
        # Step 2: Try to verify OTP with expired token
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': self.valid_phone,
            'code': code,
            'signup_token': signup_token
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 400)
        self.assertFalse(verify_response.json()['success'])
        self.assertEqual(verify_response.json()['error_code'], 'SIGNUP_SESSION_EXPIRED')
    
    # Test 5: Complete login flow with OTP
    def test_complete_login_flow_with_otp(self):
        """Test complete login flow with OTP verification"""
        # Step 1: Initiate login
        login_url = reverse('login')
        login_data = {
            'phone': self.existing_profile.phone_number,
            'method': 'phone'
        }
        
        login_response = self.client.post(
            login_url,
            data=json.dumps(login_data),
            content_type='application/json'
        )
        
        self.assertEqual(login_response.status_code, 200)
        self.assertTrue(login_response.json()['success'])
        self.assertIn('code', login_response.json())  # Mock mode
        self.assertEqual(login_response.json()['user_id'], self.existing_user.id)
        
        code = login_response.json()['code']
        
        # Step 2: Verify OTP to complete login
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': self.existing_profile.phone_number,
            'code': code
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 200)
        self.assertTrue(verify_response.json()['success'])
        self.assertTrue(verify_response.json()['valid'])
        self.assertIn('user_id', verify_response.json())
        self.assertIn('token', verify_response.json())
        self.assertEqual(verify_response.json()['user_id'], self.existing_user.id)
        
        # Verify phone verification status was updated
        self.existing_profile.refresh_from_db()
        self.assertTrue(self.existing_profile.phone_verified)
        self.assertIsNotNone(self.existing_profile.phone_verified_at)
    
    def test_login_flow_with_email(self):
        """Test login flow with email"""
        # Step 1: Initiate login
        login_url = reverse('login')
        login_data = {
            'email': self.existing_user.email,
            'method': 'email'
        }
        
        login_response = self.client.post(
            login_url,
            data=json.dumps(login_data),
            content_type='application/json'
        )
        
        self.assertEqual(login_response.status_code, 200)
        self.assertTrue(login_response.json()['success'])
        
        code = login_response.json()['code']
        
        # Step 2: Verify OTP
        verify_url = reverse('verify-otp')
        verify_data = {
            'email': self.existing_user.email,
            'code': code
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 200)
        self.assertTrue(verify_response.json()['valid'])
        self.assertEqual(verify_response.json()['user_id'], self.existing_user.id)
    
    def test_login_flow_user_not_found(self):
        """Test login flow with non-existent user"""
        login_url = reverse('login')
        login_data = {
            'phone': '+919999999999',
            'method': 'phone'
        }
        
        login_response = self.client.post(
            login_url,
            data=json.dumps(login_data),
            content_type='application/json'
        )
        
        self.assertEqual(login_response.status_code, 404)
        self.assertEqual(login_response.json()['error_code'], 'USER_NOT_FOUND')
    
    def test_verify_otp_login_user_not_found(self):
        """Test verify OTP for login when user doesn't exist"""
        # Send OTP to non-existent phone
        send_url = reverse('send-otp')
        send_data = {
            'phone_number': '+919999999999',
            'channel': 'sms'
        }
        send_response = self.client.post(
            send_url,
            data=json.dumps(send_data),
            content_type='application/json'
        )
        code = send_response.json()['code']
        
        # Try to verify OTP (login flow without signup_token)
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': '+919999999999',
            'code': code
        }
        
        verify_response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(verify_response.status_code, 404)
        self.assertEqual(verify_response.json()['error_code'], 'USER_NOT_FOUND')
    
    # Test 6: Error responses and status codes
    def test_error_response_format(self):
        """Test that error responses follow consistent format"""
        url = reverse('send-otp')
        data = {'channel': 'sms'}  # Missing phone/email
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 400)
        response_data = response.json()
        self.assertIn('success', response_data)
        self.assertFalse(response_data['success'])
        self.assertIn('message', response_data)
    
    def test_rate_limit_error_includes_retry_after(self):
        """Test that rate limit errors include retry_after field"""
        url = reverse('send-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        # Trigger rate limit
        for i in range(4):
            response = self.client.post(
                url,
                data=json.dumps(data),
                content_type='application/json'
            )
        
        self.assertEqual(response.status_code, 429)
        response_data = response.json()
        self.assertIn('retry_after', response_data)
        self.assertGreater(response_data['retry_after'], 0)
    
    def test_validation_error_status_code(self):
        """Test that validation errors return 400 status"""
        verify_url = reverse('verify-otp')
        verify_data = {
            'phone_number': 'invalid',
            'code': '123456'
        }
        
        response = self.client.post(
            verify_url,
            data=json.dumps(verify_data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 400)
    
    def test_success_response_status_code(self):
        """Test that successful requests return 200 status"""
        url = reverse('send-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
    
    def test_mock_mode_indicator(self):
        """Test that mock mode is indicated in responses"""
        url = reverse('send-otp')
        data = {
            'phone_number': self.valid_phone,
            'channel': 'sms'
        }
        
        response = self.client.post(
            url,
            data=json.dumps(data),
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, 200)
        response_data = response.json()
        self.assertTrue(response_data.get('mock', False))
        self.assertIn('code', response_data)  # Code only in mock mode
