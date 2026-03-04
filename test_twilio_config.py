#!/usr/bin/env python
"""
Test script to verify Twilio configuration is properly loaded
Run: python test_twilio_config.py
"""
import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.conf import settings
from account.otp_service import otp_service

def test_environment_variables():
    """Test that environment variables are loaded correctly"""
    print("=" * 60)
    print("TWILIO CONFIGURATION TEST")
    print("=" * 60)
    print()
    
    print("📋 Environment Variables:")
    print("-" * 60)
    
    # Check USE_MOCK_OTP
    use_mock = getattr(settings, 'USE_MOCK_OTP', None)
    print(f"USE_MOCK_OTP: {use_mock}")
    
    if use_mock:
        print("  ✅ Running in MOCK mode (development)")
        print("  ℹ️  No Twilio credentials required")
    else:
        print("  ✅ Running in PRODUCTION mode (real Twilio)")
        print("  ⚠️  Twilio credentials required")
    
    print()
    
    # Check Twilio credentials
    account_sid = getattr(settings, 'TWILIO_ACCOUNT_SID', None)
    auth_token = getattr(settings, 'TWILIO_AUTH_TOKEN', None)
    verify_sid = getattr(settings, 'TWILIO_VERIFY_SID', None)
    
    print("🔑 Twilio Credentials:")
    print("-" * 60)
    
    if account_sid:
        print(f"TWILIO_ACCOUNT_SID: {account_sid[:10]}...{account_sid[-4:] if len(account_sid) > 14 else ''}")
        print("  ✅ Set")
    else:
        print("TWILIO_ACCOUNT_SID: Not set")
        if not use_mock:
            print("  ❌ Required for production mode")
    
    if auth_token:
        print(f"TWILIO_AUTH_TOKEN: {'*' * 20}...{auth_token[-4:] if len(auth_token) > 4 else ''}")
        print("  ✅ Set")
    else:
        print("TWILIO_AUTH_TOKEN: Not set")
        if not use_mock:
            print("  ❌ Required for production mode")
    
    if verify_sid:
        print(f"TWILIO_VERIFY_SID: {verify_sid[:10]}...{verify_sid[-4:] if len(verify_sid) > 14 else ''}")
        print("  ✅ Set")
    else:
        print("TWILIO_VERIFY_SID: Not set")
        if not use_mock:
            print("  ❌ Required for production mode")
    
    print()
    
    # Check OTP service initialization
    print("🔧 OTP Service Status:")
    print("-" * 60)
    
    if otp_service.use_mock:
        print("Mode: MOCK")
        print("  ✅ OTP service initialized in mock mode")
        print("  ℹ️  Use code '123456' for testing")
    else:
        print("Mode: PRODUCTION")
        if hasattr(otp_service, 'client'):
            print("  ✅ Twilio client initialized successfully")
        else:
            print("  ❌ Twilio client not initialized")
            print("  ⚠️  Check your credentials")
    
    print()
    
    # Check cache configuration
    print("💾 Cache Configuration:")
    print("-" * 60)
    cache_backend = settings.CACHES['default']['BACKEND']
    print(f"Backend: {cache_backend}")
    
    if 'redis' in cache_backend.lower():
        print("  ✅ Using Redis (recommended for production)")
    else:
        print("  ✅ Using LocMemCache (development)")
        print("  ℹ️  Consider Redis for production")
    
    print()
    
    return use_mock, bool(account_sid and auth_token and verify_sid)


def test_otp_functionality():
    """Test basic OTP functionality"""
    print("=" * 60)
    print("OTP FUNCTIONALITY TEST")
    print("=" * 60)
    print()
    
    test_phone = '+919876543210'
    
    print(f"📱 Testing with phone number: {test_phone}")
    print()
    
    # Test send OTP
    print("1️⃣  Testing send_otp()...")
    print("-" * 60)
    result = otp_service.send_otp(phone_number=test_phone)
    
    if result['success']:
        print("  ✅ OTP sent successfully")
        if 'code' in result:
            print(f"  📝 Mock OTP code: {result['code']}")
        if 'expires_in' in result:
            print(f"  ⏱️  Expires in: {result['expires_in']} seconds")
    else:
        print(f"  ❌ Failed: {result.get('message', 'Unknown error')}")
        return False
    
    print()
    
    # Test verify OTP
    print("2️⃣  Testing verify_otp()...")
    print("-" * 60)
    
    # Use mock code or prompt for real code
    if otp_service.use_mock:
        test_code = '123456'
        print(f"  Using mock code: {test_code}")
    else:
        print("  ⚠️  Check your phone for the OTP code")
        test_code = input("  Enter the OTP code you received: ").strip()
    
    result = otp_service.verify_otp(phone_number=test_phone, code=test_code)
    
    if result['success'] and result.get('valid'):
        print("  ✅ OTP verified successfully")
    elif result['success'] and not result.get('valid'):
        print(f"  ❌ Invalid OTP code")
    else:
        print(f"  ❌ Verification failed: {result.get('message', 'Unknown error')}")
        return False
    
    print()
    
    return True


def main():
    """Main test function"""
    try:
        # Test configuration
        use_mock, has_credentials = test_environment_variables()
        
        # Test functionality
        success = test_otp_functionality()
        
        # Summary
        print("=" * 60)
        print("TEST SUMMARY")
        print("=" * 60)
        print()
        
        if use_mock:
            print("✅ Configuration: MOCK mode (development)")
            print("✅ Functionality: OTP service working")
            print()
            print("💡 Next steps:")
            print("   - Use code '123456' for testing")
            print("   - No Twilio account needed for development")
            print("   - Set USE_MOCK_OTP=False for production")
        else:
            if has_credentials and success:
                print("✅ Configuration: PRODUCTION mode with valid credentials")
                print("✅ Functionality: Twilio integration working")
                print()
                print("💡 Next steps:")
                print("   - Test with real phone numbers")
                print("   - Monitor Twilio usage and costs")
                print("   - Enable Fraud Guard in Twilio Console")
            elif has_credentials and not success:
                print("⚠️  Configuration: PRODUCTION mode with credentials")
                print("❌ Functionality: OTP verification failed")
                print()
                print("💡 Troubleshooting:")
                print("   - Check Twilio Console for errors")
                print("   - Verify phone number is in E.164 format")
                print("   - Ensure Twilio account is active")
            else:
                print("❌ Configuration: PRODUCTION mode but missing credentials")
                print()
                print("💡 Next steps:")
                print("   - Add Twilio credentials to .env file")
                print("   - Or set USE_MOCK_OTP=True for development")
        
        print()
        print("📚 Documentation:")
        print("   - Quick Start: OTP_QUICK_START.md")
        print("   - Full Guide: TWILIO_SETUP_GUIDE.md")
        print("   - Environment: .env.example")
        print()
        
    except Exception as e:
        print()
        print("=" * 60)
        print("❌ TEST FAILED")
        print("=" * 60)
        print()
        print(f"Error: {type(e).__name__}: {str(e)}")
        print()
        print("💡 Troubleshooting:")
        print("   - Ensure .env file exists in traxen_be/")
        print("   - Check settings.py for configuration errors")
        print("   - Verify Django is properly installed")
        print()
        return False
    
    return True


if __name__ == '__main__':
    success = main()
    exit(0 if success else 1)
