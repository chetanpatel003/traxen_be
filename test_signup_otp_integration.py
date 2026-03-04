"""
Test script for OTP-integrated signup flow

This script tests the complete signup flow:
1. User submits signup data
2. Signup data is cached and OTP is sent
3. User verifies OTP
4. User account is created
"""
import os
import sys
import django

# Setup Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.test import RequestFactory
from django.contrib.auth.models import User
from django.core.cache import cache
from api.auth_views import signup_view
from api.otp_views import verify_otp_view
from account.models import UserProfile
import json


def test_signup_otp_flow():
    """Test the complete signup flow with OTP verification"""
    
    print("\n" + "="*60)
    print("Testing OTP-Integrated Signup Flow")
    print("="*60)
    
    # Clean up any existing test data
    test_phone = "+919876543210"
    test_email = "test@example.com"
    
    # Delete existing test users
    User.objects.filter(username__startswith='9876543210').delete()
    User.objects.filter(email=test_email).delete()
    
    # Clear cache
    cache.clear()
    
    factory = RequestFactory()
    
    # Step 1: Submit signup data
    print("\n1. Testing signup endpoint (should NOT create user yet)...")
    signup_data = {
        'phone': test_phone,
        'method': 'phone'
    }
    
    request = factory.post('/api/auth/signup/', data=signup_data, content_type='application/json')
    response = signup_view(request)
    
    print(f"   Status Code: {response.status_code}")
    print(f"   Response: {json.dumps(response.data, indent=2)}")
    
    if response.status_code != 200:
        print("   ❌ FAILED: Expected status 200")
        return False
    
    if 'signup_token' not in response.data:
        print("   ❌ FAILED: No signup_token in response")
        return False
    
    signup_token = response.data['signup_token']
    print(f"   ✓ Signup token received: {signup_token[:20]}...")
    
    # Verify user was NOT created yet
    user_count = User.objects.filter(username__startswith='9876543210').count()
    if user_count > 0:
        print(f"   ❌ FAILED: User was created prematurely (count: {user_count})")
        return False
    print("   ✓ User NOT created yet (as expected)")
    
    # Verify signup data is in cache
    cache_key = f"signup_data:{signup_token}"
    cached_data = cache.get(cache_key)
    if not cached_data:
        print("   ❌ FAILED: Signup data not found in cache")
        return False
    print(f"   ✓ Signup data cached: {cached_data}")
    
    # Get OTP code (in mock mode)
    otp_code = response.data.get('code', '123456')
    print(f"   ✓ OTP code (mock): {otp_code}")
    
    # Step 2: Verify OTP and create user
    print("\n2. Testing OTP verification (should create user)...")
    verify_data = {
        'phone_number': test_phone,
        'code': otp_code,
        'signup_token': signup_token
    }
    
    request = factory.post('/api/auth/verify-otp/', data=verify_data, content_type='application/json')
    response = verify_otp_view(request)
    
    print(f"   Status Code: {response.status_code}")
    print(f"   Response: {json.dumps(response.data, indent=2)}")
    
    if response.status_code != 200:
        print("   ❌ FAILED: Expected status 200")
        return False
    
    if not response.data.get('valid'):
        print("   ❌ FAILED: OTP not marked as valid")
        return False
    
    if 'user_id' not in response.data:
        print("   ❌ FAILED: No user_id in response")
        return False
    
    user_id = response.data['user_id']
    auth_token = response.data.get('token')
    print(f"   ✓ User created with ID: {user_id}")
    print(f"   ✓ Auth token: {auth_token[:20]}...")
    
    # Step 3: Verify user was created correctly
    print("\n3. Verifying user account...")
    try:
        user = User.objects.get(id=user_id)
        profile = user.profile
        
        print(f"   ✓ User found: {user.username}")
        print(f"   ✓ Phone number: {profile.phone_number}")
        print(f"   ✓ Phone verified: {profile.phone_verified}")
        print(f"   ✓ Phone verified at: {profile.phone_verified_at}")
        print(f"   ✓ Profile completed: {profile.profile_completed}")
        
        if profile.phone_number != test_phone:
            print(f"   ❌ FAILED: Phone number mismatch")
            return False
        
        if not profile.phone_verified:
            print(f"   ❌ FAILED: Phone not marked as verified")
            return False
        
        if not profile.phone_verified_at:
            print(f"   ❌ FAILED: Phone verified timestamp not set")
            return False
        
    except User.DoesNotExist:
        print(f"   ❌ FAILED: User {user_id} not found")
        return False
    
    # Step 4: Verify cached signup data was cleared
    print("\n4. Verifying cache cleanup...")
    cached_data = cache.get(cache_key)
    if cached_data:
        print("   ❌ FAILED: Signup data still in cache")
        return False
    print("   ✓ Signup data cleared from cache")
    
    # Step 5: Test duplicate signup prevention
    print("\n5. Testing duplicate signup prevention...")
    request = factory.post('/api/auth/signup/', data=signup_data, content_type='application/json')
    response = signup_view(request)
    
    print(f"   Status Code: {response.status_code}")
    if response.status_code == 400:
        print("   ✓ Duplicate signup correctly rejected")
    else:
        print(f"   ❌ FAILED: Expected status 400, got {response.status_code}")
        return False
    
    print("\n" + "="*60)
    print("✅ ALL TESTS PASSED!")
    print("="*60)
    
    # Cleanup
    user.delete()
    cache.clear()
    
    return True


def test_expired_signup_token():
    """Test that expired signup tokens are handled correctly"""
    
    print("\n" + "="*60)
    print("Testing Expired Signup Token Handling")
    print("="*60)
    
    test_phone = "+919876543211"
    
    # Delete existing test users
    User.objects.filter(username__startswith='9876543211').delete()
    cache.clear()
    
    factory = RequestFactory()
    
    # Step 1: Submit signup
    print("\n1. Submitting signup...")
    signup_data = {
        'phone': test_phone,
        'method': 'phone'
    }
    
    request = factory.post('/api/auth/signup/', data=signup_data, content_type='application/json')
    response = signup_view(request)
    
    if response.status_code != 200:
        print(f"   ❌ FAILED: Signup failed with status {response.status_code}")
        return False
    
    signup_token = response.data['signup_token']
    otp_code = response.data.get('code', '123456')
    print(f"   ✓ Signup token: {signup_token[:20]}...")
    
    # Step 2: Clear cache to simulate expiration
    print("\n2. Simulating token expiration...")
    cache_key = f"signup_data:{signup_token}"
    cache.delete(cache_key)
    print("   ✓ Cache cleared")
    
    # Step 3: Try to verify with expired token
    print("\n3. Attempting verification with expired token...")
    verify_data = {
        'phone_number': test_phone,
        'code': otp_code,
        'signup_token': signup_token
    }
    
    request = factory.post('/api/auth/verify-otp/', data=verify_data, content_type='application/json')
    response = verify_otp_view(request)
    
    print(f"   Status Code: {response.status_code}")
    print(f"   Response: {json.dumps(response.data, indent=2)}")
    
    if response.status_code == 400 and response.data.get('error_code') == 'SIGNUP_SESSION_EXPIRED':
        print("   ✓ Expired token correctly rejected")
    else:
        print(f"   ❌ FAILED: Expected SIGNUP_SESSION_EXPIRED error")
        return False
    
    # Verify user was NOT created
    user_count = User.objects.filter(username__startswith='9876543211').count()
    if user_count > 0:
        print(f"   ❌ FAILED: User was created despite expired token")
        return False
    print("   ✓ User NOT created (as expected)")
    
    print("\n" + "="*60)
    print("✅ EXPIRED TOKEN TEST PASSED!")
    print("="*60)
    
    cache.clear()
    return True


if __name__ == '__main__':
    try:
        success1 = test_signup_otp_flow()
        success2 = test_expired_signup_token()
        
        if success1 and success2:
            print("\n🎉 All integration tests passed!")
            sys.exit(0)
        else:
            print("\n❌ Some tests failed")
            sys.exit(1)
    except Exception as e:
        print(f"\n❌ Test failed with exception: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
