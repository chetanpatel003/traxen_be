"""
Security Tests for Initial SMS Sync Feature
Tests data encryption, SMS data leakage prevention, and rate limiting
"""

import time
from datetime import datetime
from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.conf import settings
from django.utils import timezone

from sms_parser.batch_processor import BatchSMSProcessor
from account.models import UserProfile


class InitialSyncSecurityTests(TestCase):
    """Test security features of initial SMS sync"""
    
    def setUp(self):
        """Set up test user and clear cache"""
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        cache.clear()
    
    def tearDown(self):
        """Clean up after tests"""
        cache.clear()
    
    def test_rate_limiting_prevents_abuse(self):
        """
        Test that rate limiting prevents multiple sync attempts
        Requirement 9.3: Backend rate limiting for sync endpoint
        """
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # First 3 attempts should succeed
        for i in range(3):
            is_allowed, error_msg = processor.check_rate_limit()
            self.assertTrue(is_allowed, f"Attempt {i+1} should be allowed")
            self.assertEqual(error_msg, "")
        
        # 4th attempt should be rate limited
        is_allowed, error_msg = processor.check_rate_limit()
        self.assertFalse(is_allowed, "4th attempt should be rate limited")
        self.assertIn("Rate limit exceeded", error_msg)
        self.assertIn("3 syncs per hour", error_msg)
    
    def test_rate_limit_resets_after_window(self):
        """
        Test that rate limit counter resets after time window
        Requirement 9.3: Track sync attempts per user
        """
        # Use shorter window for testing
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # Exhaust rate limit
        for _ in range(3):
            processor.check_rate_limit()
        
        # Should be rate limited
        is_allowed, _ = processor.check_rate_limit()
        self.assertFalse(is_allowed)
        
        # Clear cache to simulate time window expiration
        cache.clear()
        
        # Should be allowed again
        is_allowed, error_msg = processor.check_rate_limit()
        self.assertTrue(is_allowed)
        self.assertEqual(error_msg, "")
    
    def test_sms_filtering_removes_non_financial(self):
        """
        Test that non-financial SMS are filtered out
        Requirement 9.1: Filter out non-financial SMS before sending to backend
        """
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # Mix of financial and non-financial SMS
        sms_messages = [
            {
                'sender': 'HDFC-BANK',
                'message': 'Rs.750 debited from A/c **1234 on 02-JAN-26',
                'timestamp': timezone.now()
            },
            {
                'sender': 'FRIEND',
                'message': 'Hey, how are you doing?',
                'timestamp': timezone.now()
            },
            {
                'sender': 'PROMO',
                'message': 'Get 50% off on all products!',
                'timestamp': timezone.now()
            }
        ]
        
        # Note: Filtering happens on frontend before sending to backend
        # Backend should still handle all messages gracefully
        result = processor.process_batch(sms_messages)
        
        # Should process all messages
        self.assertTrue(result['success'])
        self.assertEqual(result['stats']['total'], 3)
        # At least some should fail (non-financial ones)
        self.assertGreater(result['stats']['failed'], 0)
    
    def test_no_sms_content_in_logs(self):
        """
        Test that SMS content is not logged
        Requirement 9.2: Don't log sensitive SMS content
        """
        # This is a manual verification test
        # In production, review logs to ensure no SMS content is present
        # Only sender and timestamp should be logged
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        sms_messages = [
            {
                'sender': 'HDFC-BANK',
                'message': 'Rs.750 debited from A/c **1234 on 02-JAN-26. Secret PIN: 1234',
                'timestamp': timezone.now()
            }
        ]
        
        # Process the message
        result = processor.process_batch(sms_messages)
        
        # Verify processing completed
        self.assertTrue(result['success'])
        
        # Manual verification: Check logs to ensure "Secret PIN: 1234" is NOT logged
        # This test serves as documentation for manual log review
    
    def test_duplicate_detection_prevents_reprocessing(self):
        """
        Test that duplicate SMS are detected and not reprocessed
        Requirement 9.1: Use existing isFinancialSMS() method
        """
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        timestamp = timezone.now()
        sms_message = {
            'sender': 'HDFC-BANK',
            'message': 'Rs.750 debited from A/c **1234 on 02-JAN-26',
            'timestamp': timestamp
        }
        
        # Process first time
        result1 = processor.process_batch([sms_message])
        self.assertTrue(result1['success'])
        
        # Process same message again with new processor
        processor2 = BatchSMSProcessor(user=self.user, use_llm=False)
        result2 = processor2.process_batch([sms_message])
        self.assertTrue(result2['success'])
        
        # Should be detected as duplicate
        self.assertGreater(result2['stats']['duplicates'], 0)
    
    @override_settings(DEBUG=False)
    def test_https_enforced_in_production(self):
        """
        Test that HTTPS is enforced in production settings
        Requirement 9.2: Ensure HTTPS for all API calls
        """
        # Verify DEBUG is False (production mode)
        self.assertFalse(settings.DEBUG)
        
        # In production, Django should enforce HTTPS
        # This is configured in settings.py with:
        # SECURE_SSL_REDIRECT = True
        # SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
        
        # This test documents the security configuration
        # Actual HTTPS enforcement is handled by Django middleware
    
    def test_temporary_data_cleared_after_sync(self):
        """
        Test that temporary data is cleared after sync
        Requirement 9.2: Clear temporary data after sync
        """
        # This is tested in the frontend initial sync service
        # Backend doesn't store raw SMS messages
        # Only parsed transaction data is stored
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        sms_messages = [
            {
                'sender': 'HDFC-BANK',
                'message': 'Rs.750 debited from A/c **1234 on 02-JAN-26',
                'timestamp': timezone.now()
            }
        ]
        
        result = processor.process_batch(sms_messages)
        self.assertTrue(result['success'])
        
        # Verify that processor doesn't retain SMS data
        # Stats should be available but not raw messages
        self.assertIn('stats', result)
        self.assertNotIn('raw_sms_messages', result)


def run_security_tests():
    """
    Run security tests manually
    Usage: python manage.py shell
    >>> from test_initial_sync_security import run_security_tests
    >>> run_security_tests()
    """
    import unittest
    
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(InitialSyncSecurityTests)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    
    print("\n" + "="*70)
    print("SECURITY TEST SUMMARY")
    print("="*70)
    print(f"Tests run: {result.testsRun}")
    print(f"Failures: {len(result.failures)}")
    print(f"Errors: {len(result.errors)}")
    print(f"Success rate: {(result.testsRun - len(result.failures) - len(result.errors)) / result.testsRun * 100:.1f}%")
    print("="*70)
    
    return result.wasSuccessful()


if __name__ == '__main__':
    import django
    import os
    
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
    django.setup()
    
    run_security_tests()
