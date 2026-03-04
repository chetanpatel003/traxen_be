#!/usr/bin/env python
"""
Test script for OTP endpoints
"""
import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.test import RequestFactory
from api.otp_views import send_otp_view, verify_otp_view, resend_otp_view
import json


def test_send_otp():
    """Test send OTP endpoint"""
    print("\n=== Testing Send OTP ===")
    factory = RequestFactory()
    
    # Test with phone number
    data = {
        'phone_number': '+919876543210',
        'channel': 'sms'
    }
    request = factory.post('/api/auth/send-otp/', data=json.dumps(data), content_type='application/json')
    response = send_otp_view(request)
    
    print(f"Status Code: {response.status_code}")
    print(f"Response: {response.data}")
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    assert response.data['success'] == True, "Expected success=True"
    print("✓ Send OTP test passed")
    
    return response.data.get('code')  # Return mock code for verification


def test_verify_otp(code):
    """Test verify OTP endpoint"""
    print("\n=== Testing Verify OTP ===")
    factory = RequestFactory()
    
    # Test with correct code
    data = {
        'phone_number': '+919876543210',
        'code': code
    }
    request = factory.post('/api/auth/verify-otp/', data=json.dumps(data), content_type='application/json')
    response = verify_otp_view(request)
    
    print(f"Status Code: {response.status_code}")
    print(f"Response: {response.data}")
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    assert response.data['success'] == True, "Expected success=True"
    assert response.data['valid'] == True, "Expected valid=True"
    print("✓ Verify OTP test passed")


def test_verify_otp_invalid():
    """Test verify OTP with invalid code"""
    print("\n=== Testing Verify OTP (Invalid Code) ===")
    factory = RequestFactory()
    
    # First send OTP
    data = {'phone_number': '+919876543211', 'channel': 'sms'}
    request = factory.post('/api/auth/send-otp/', data=json.dumps(data), content_type='application/json')
    send_otp_view(request)
    
    # Test with incorrect code
    data = {
        'phone_number': '+919876543211',
        'code': '000000'
    }
    request = factory.post('/api/auth/verify-otp/', data=json.dumps(data), content_type='application/json')
    response = verify_otp_view(request)
    
    print(f"Status Code: {response.status_code}")
    print(f"Response: {response.data}")
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    assert response.data['valid'] == False, "Expected valid=False"
    print("✓ Invalid OTP test passed")


def test_resend_otp():
    """Test resend OTP endpoint"""
    print("\n=== Testing Resend OTP ===")
    factory = RequestFactory()
    
    # Test resend with cooldown
    data = {
        'phone_number': '+919876543212',
        'channel': 'sms'
    }
    
    # First resend (should succeed)
    request = factory.post('/api/auth/resend-otp/', data=json.dumps(data), content_type='application/json')
    response1 = resend_otp_view(request)
    print(f"First resend - Status: {response1.status_code}")
    assert response1.status_code == 200, f"Expected 200, got {response1.status_code}"
    
    # Immediate second resend (should trigger cooldown)
    request = factory.post('/api/auth/resend-otp/', data=json.dumps(data), content_type='application/json')
    response2 = resend_otp_view(request)
    
    print(f"Second resend Status Code: {response2.status_code}")
    print(f"Second resend Response: {response2.data}")
    
    # Should get cooldown error
    assert response2.status_code == 429, f"Expected 429 (cooldown), got {response2.status_code}"
    assert response2.data['error_code'] == 'RESEND_COOLDOWN', "Expected RESEND_COOLDOWN error"
    print("✓ Resend OTP cooldown test passed")


def test_rate_limiting():
    """Test rate limiting"""
    print("\n=== Testing Rate Limiting ===")
    factory = RequestFactory()
    
    phone = '+919876543213'
    
    # Send multiple OTPs to trigger rate limit
    for i in range(4):
        data = {'phone_number': phone, 'channel': 'sms'}
        request = factory.post('/api/auth/send-otp/', data=json.dumps(data), content_type='application/json')
        response = send_otp_view(request)
        print(f"Attempt {i+1} - Status: {response.status_code}")
        
        if i < 3:
            assert response.status_code == 200, f"Expected 200 on attempt {i+1}"
        else:
            # 4th attempt should be rate limited
            assert response.status_code == 429, f"Expected 429 on attempt {i+1}"
            assert response.data['error_code'] == 'RATE_LIMIT_EXCEEDED', "Expected RATE_LIMIT_EXCEEDED"
    
    print("✓ Rate limiting test passed")


def test_validation():
    """Test input validation"""
    print("\n=== Testing Input Validation ===")
    factory = RequestFactory()
    
    # Test missing phone number
    data = {'channel': 'sms'}
    request = factory.post('/api/auth/send-otp/', data=json.dumps(data), content_type='application/json')
    response = send_otp_view(request)
    
    print(f"Missing phone - Status: {response.status_code}")
    assert response.status_code == 400, "Expected 400 for missing phone"
    
    # Test invalid phone format
    data = {'phone_number': '1234567890', 'channel': 'sms'}
    request = factory.post('/api/auth/send-otp/', data=json.dumps(data), content_type='application/json')
    response = send_otp_view(request)
    
    print(f"Invalid format - Status: {response.status_code}")
    assert response.status_code == 400, "Expected 400 for invalid format"
    
    print("✓ Validation test passed")


if __name__ == '__main__':
    print("Starting OTP Endpoint Tests...")
    print("=" * 50)
    
    try:
        # Run tests
        code = test_send_otp()
        test_verify_otp(code)
        test_verify_otp_invalid()
        test_resend_otp()
        test_rate_limiting()
        test_validation()
        
        print("\n" + "=" * 50)
        print("✓ All tests passed!")
        print("=" * 50)
        
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
