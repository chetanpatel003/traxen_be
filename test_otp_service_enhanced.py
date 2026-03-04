#!/usr/bin/env python
"""
Test script for enhanced OTP service
Tests all the new production features
"""
import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
sys.path.insert(0, os.path.dirname(__file__))
django.setup()

from account.otp_service import otp_service

def test_phone_validation():
    """Test phone number validation"""
    print("\n=== Testing Phone Number Validation ===")
    
    # Valid phone numbers
    valid_phones = ['+919876543210', '+14155552671', '+442071234567']
    for phone in valid_phones:
        is_valid, error = otp_service._validate_phone_number(phone)
        print(f"✓ {phone}: Valid={is_valid}")
    
    # Invalid phone numbers
    invalid_phones = ['9876543210', '+91 98765 43210', 'invalid', '', None]
    for phone in invalid_phones:
        is_valid, error = otp_service._validate_phone_number(phone)
        print(f"✗ {phone}: Valid={is_valid}, Error={error}")

def test_send_otp():
    """Test sending OTP with validation"""
    print("\n=== Testing Send OTP ===")
    
    # Test with valid phone
    result = otp_service.send_otp(phone_number='+919876543210', channel='sms')
    print(f"Send OTP (valid): success={result['success']}, message={result['message']}")
    if result.get('code'):
        print(f"  Mock code: {result['code']}")
    
    # Test with invalid phone
    result = otp_service.send_otp(phone_number='invalid', channel='sms')
    print(f"Send OTP (invalid): success={result['success']}, error={result.get('error_code')}")
    
    # Test without phone
    result = otp_service.send_otp()
    print(f"Send OTP (missing): success={result['success']}, error={result.get('error_code')}")

def test_verify_otp():
    """Test verifying OTP"""
    print("\n=== Testing Verify OTP ===")
    
    phone = '+919876543210'
    
    # Send OTP first
    send_result = otp_service.send_otp(phone_number=phone)
    if send_result['success']:
        code = send_result.get('code', '123456')
        print(f"OTP sent: {code}")
        
        # Verify with correct code
        verify_result = otp_service.verify_otp(phone_number=phone, code=code)
        print(f"Verify (correct): success={verify_result['success']}, valid={verify_result.get('valid')}")
        
        # Send again for wrong code test
        otp_service.send_otp(phone_number=phone)
        
        # Verify with wrong code
        verify_result = otp_service.verify_otp(phone_number=phone, code='000000')
        print(f"Verify (wrong): success={verify_result['success']}, valid={verify_result.get('valid')}")

def test_rate_limiting():
    """Test rate limiting"""
    print("\n=== Testing Rate Limiting ===")
    
    phone = '+919999999999'
    
    # Send multiple OTPs to trigger rate limit
    for i in range(4):
        result = otp_service.send_otp(phone_number=phone)
        print(f"Attempt {i+1}: success={result['success']}, error={result.get('error_code')}")
        if not result['success']:
            print(f"  Rate limit hit! Retry after: {result.get('retry_after')}s")
            break

def test_resend_cooldown():
    """Test resend cooldown"""
    print("\n=== Testing Resend Cooldown ===")
    
    phone = '+918888888888'
    
    # Send OTP
    result = otp_service.send_otp(phone_number=phone)
    print(f"Initial send: success={result['success']}")
    
    # Try to resend immediately
    result = otp_service.resend_otp(phone_number=phone)
    print(f"Immediate resend: success={result['success']}, error={result.get('error_code')}")
    if not result['success']:
        print(f"  Cooldown active! Retry after: {result.get('retry_after')}s")

def test_suspicious_activity():
    """Test suspicious activity detection"""
    print("\n=== Testing Suspicious Activity Detection ===")
    
    phone = '+917777777777'
    
    # Send OTP
    send_result = otp_service.send_otp(phone_number=phone)
    
    # Try multiple wrong verifications
    print("Attempting multiple wrong verifications...")
    for i in range(6):
        result = otp_service.verify_otp(phone_number=phone, code='000000')
        print(f"  Attempt {i+1}: valid={result.get('valid')}, remaining={result.get('remaining_attempts')}")

def main():
    """Run all tests"""
    print("=" * 60)
    print("Enhanced OTP Service Test Suite")
    print("=" * 60)
    print(f"Mock mode: {otp_service.use_mock}")
    
    try:
        test_phone_validation()
        test_send_otp()
        test_verify_otp()
        test_rate_limiting()
        test_resend_cooldown()
        test_suspicious_activity()
        
        print("\n" + "=" * 60)
        print("All tests completed!")
        print("=" * 60)
    except Exception as e:
        print(f"\n❌ Error during testing: {e}")
        import traceback
        traceback.print_exc()

if __name__ == '__main__':
    main()
