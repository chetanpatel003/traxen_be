"""
Unit and Integration tests for Initial SMS Sync API endpoints
Tests API endpoints, batch processing, and performance
"""
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework import status
from decimal import Decimal
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

from account.models import UserProfile
from sms_parser.models import PendingTransaction, SMSMessage
from transaction.models import Merchant, Category
from sms_parser.batch_processor import BatchSMSProcessor


class InitialSyncStatusAPITestCase(TestCase):
    """Test GET /api/sms/initial-sync-status/ endpoint"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)
    
    def test_get_sync_status_not_completed(self):
        """Test getting sync status when not completed"""
        response = self.client.get(
            '/api/sms/initial-sync-status/',
            {'user_id': self.user.id}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['sync_completed'])
        self.assertIsNone(response.data['sync_timestamp'])
        self.assertEqual(response.data['transaction_count'], 0)
        self.assertIn('account_age_days', response.data)
    
    def test_get_sync_status_completed(self):
        """Test getting sync status when completed"""
        # Mark sync as completed
        self.profile.initial_sync_completed = True
        self.profile.initial_sync_timestamp = timezone.now()
        self.profile.initial_sync_transaction_count = 50
        self.profile.save()
        
        response = self.client.get(
            '/api/sms/initial-sync-status/',
            {'user_id': self.user.id}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['sync_completed'])
        self.assertIsNotNone(response.data['sync_timestamp'])
        self.assertEqual(response.data['transaction_count'], 50)
    
    def test_get_sync_status_missing_user_id(self):
        """Test error when user_id is missing"""
        response = self.client.get('/api/sms/initial-sync-status/')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
    
    def test_get_sync_status_invalid_user(self):
        """Test error when user doesn't exist"""
        response = self.client.get(
            '/api/sms/initial-sync-status/',
            {'user_id': 99999}
        )
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)


class MarkSyncCompleteAPITestCase(TestCase):
    """Test POST /api/sms/mark-initial-sync-complete/ endpoint"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)
    
    def test_mark_sync_complete_success(self):
        """Test successfully marking sync as complete"""
        response = self.client.post(
            '/api/sms/mark-initial-sync-complete/',
            {
                'user_id': self.user.id,
                'transaction_count': 75
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        
        # Verify database update
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.initial_sync_completed)
        self.assertIsNotNone(self.profile.initial_sync_timestamp)
        self.assertEqual(self.profile.initial_sync_transaction_count, 75)
    
    def test_mark_sync_complete_missing_fields(self):
        """Test error when required fields are missing"""
        response = self.client.post(
            '/api/sms/mark-initial-sync-complete/',
            {'user_id': self.user.id},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_mark_sync_complete_invalid_user(self):
        """Test error when user doesn't exist"""
        response = self.client.post(
            '/api/sms/mark-initial-sync-complete/',
            {
                'user_id': 99999,
                'transaction_count': 50
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class InitialSyncAPITestCase(TestCase):
    """Test POST /api/sms/initial-sync/ endpoint"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)
        
        # Create test categories
        self.category = Category.objects.create(
            name='Food & Dining',
            is_expense=True
        )
        
        # Clear cache before each test
        cache.clear()
    
    def _create_sample_sms_messages(self, count=5):
        """Helper to create sample SMS messages"""
        now = timezone.now()
        messages = []
        
        for i in range(count):
            messages.append({
                'sender': 'HDFCBK',
                'message': f'Rs.{100 * (i + 1)}.00 debited from A/c XX1234 on {now.strftime("%d-%b-%y")} at Merchant{i}',
                'timestamp': (now - timedelta(days=i)).isoformat()
            })
        
        return messages
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_initial_sync_success(self, mock_parser):
        """Test successful initial sync"""
        # Mock parser to return successful parse
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        sms_messages = self._create_sample_sms_messages(3)
        
        response = self.client.post(
            '/api/sms/initial-sync/',
            {
                'user_id': self.user.id,
                'sms_messages': sms_messages,
                'is_initial_sync': True
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['results']['total_sms'], 3)
        self.assertGreater(response.data['results']['successful'], 0)
        self.assertIn('pending_transactions', response.data)
    
    def test_initial_sync_already_completed(self):
        """Test error when initial sync already completed"""
        # Mark sync as completed
        self.profile.initial_sync_completed = True
        self.profile.save()
        
        sms_messages = self._create_sample_sms_messages(2)
        
        response = self.client.post(
            '/api/sms/initial-sync/',
            {
                'user_id': self.user.id,
                'sms_messages': sms_messages,
                'is_initial_sync': True
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])
        self.assertIn('already completed', response.data['error'])
    
    def test_initial_sync_invalid_user(self):
        """Test error when user doesn't exist"""
        sms_messages = self._create_sample_sms_messages(2)
        
        response = self.client.post(
            '/api/sms/initial-sync/',
            {
                'user_id': 99999,
                'sms_messages': sms_messages,
                'is_initial_sync': True
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_initial_sync_missing_fields(self):
        """Test error when required fields are missing"""
        response = self.client.post(
            '/api/sms/initial-sync/',
            {'user_id': self.user.id},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_initial_sync_invalid_sms_format(self):
        """Test error when SMS messages have invalid format"""
        response = self.client.post(
            '/api/sms/initial-sync/',
            {
                'user_id': self.user.id,
                'sms_messages': [
                    {'sender': 'HDFCBK'}  # Missing required fields
                ],
                'is_initial_sync': True
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class BatchProcessingIntegrationTestCase(TestCase):
    """Integration tests for batch processing functionality"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        
        # Create test categories
        Category.objects.create(name='Food & Dining', is_expense=True)
        Category.objects.create(name='Shopping', is_expense=True)
        
        # Clear cache
        cache.clear()
    
    def _create_realistic_sms_batch(self, count=10):
        """Helper to create realistic SMS messages"""
        now = timezone.now()
        messages = []
        
        senders = ['HDFCBK', 'SBIINB', 'ICICIB', 'AXISBK']
        merchants = ['Swiggy', 'Amazon', 'Zomato', 'BigBasket', 'Flipkart']
        
        for i in range(count):
            sender = senders[i % len(senders)]
            merchant = merchants[i % len(merchants)]
            amount = 100 + (i * 50)
            
            messages.append({
                'sender': sender,
                'message': f'Rs.{amount}.00 debited from A/c XX1234 on {(now - timedelta(days=i)).strftime("%d-%b-%y")} at {merchant}',
                'timestamp': now - timedelta(days=i)
            })
        
        return messages
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_batch_processing_small_volume(self, mock_parser):
        """Test batch processing with small SMS volume (< 50)"""
        # Mock parser
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        sms_messages = self._create_realistic_sms_batch(20)
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        self.assertEqual(result['stats']['total'], 20)
        self.assertGreater(result['stats']['successful'], 0)
        self.assertLessEqual(result['stats']['processing_time'], 30)
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_batch_processing_large_volume(self, mock_parser):
        """Test batch processing with large SMS volume (> 50)"""
        # Mock parser
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        sms_messages = self._create_realistic_sms_batch(100)
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        self.assertEqual(result['stats']['total'], 100)
        self.assertGreater(result['stats']['successful'], 0)
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_duplicate_detection(self, mock_parser):
        """Test that duplicate SMS messages are detected"""
        # Mock parser
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # Create duplicate messages
        now = timezone.now()
        sms_messages = [
            {
                'sender': 'HDFCBK',
                'message': 'Rs.500.00 debited from A/c XX1234',
                'timestamp': now
            },
            {
                'sender': 'HDFCBK',
                'message': 'Rs.500.00 debited from A/c XX1234',
                'timestamp': now
            }
        ]
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        self.assertEqual(result['stats']['total'], 2)
        # Second message should be detected as duplicate
        self.assertGreater(result['stats']['duplicates'], 0)
    
    def test_rate_limiting(self):
        """Test that rate limiting prevents excessive syncs"""
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # Simulate multiple sync attempts
        for i in range(3):
            is_allowed, _ = processor.check_rate_limit()
            self.assertTrue(is_allowed)
        
        # Fourth attempt should be rate limited
        is_allowed, error_msg = processor.check_rate_limit()
        self.assertFalse(is_allowed)
        self.assertIn('Rate limit', error_msg)
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_max_sms_limit(self, mock_parser):
        """Test that SMS count is limited to MAX_SMS_PER_SYNC"""
        # Mock parser
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        
        # Create more than MAX_SMS_PER_SYNC messages
        sms_messages = self._create_realistic_sms_batch(600)
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        # Should only process MAX_SMS_PER_SYNC (500)
        self.assertEqual(result['stats']['total'], 500)


class PerformanceTestCase(TestCase):
    """Performance tests for initial sync"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        
        # Create test categories
        Category.objects.create(name='Food & Dining', is_expense=True)
        
        # Clear cache
        cache.clear()
    
    def _create_sms_batch(self, count):
        """Helper to create SMS batch"""
        now = timezone.now()
        messages = []
        
        for i in range(count):
            messages.append({
                'sender': 'HDFCBK',
                'message': f'Rs.{100 + i}.00 debited from A/c XX1234',
                'timestamp': now - timedelta(days=i)
            })
        
        return messages
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_performance_100_sms(self, mock_parser):
        """Test processing time for 100 SMS messages"""
        # Mock parser for fast execution
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        sms_messages = self._create_sms_batch(100)
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        # Should complete in reasonable time (< 30 seconds)
        self.assertLess(result['stats']['processing_time'], 30)
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_performance_500_sms(self, mock_parser):
        """Test processing time for 500 SMS messages (max limit)"""
        # Mock parser for fast execution
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        sms_messages = self._create_sms_batch(500)
        
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        # Should complete in reasonable time (< 60 seconds)
        self.assertLess(result['stats']['processing_time'], 60)
    
    @patch('sms_parser.batch_processor.get_hybrid_parser')
    def test_memory_efficiency(self, mock_parser):
        """Test that batch processing doesn't consume excessive memory"""
        # Mock parser
        mock_parser_instance = MagicMock()
        mock_parser_instance.parse.return_value = {
            'parsed': True,
            'amount': Decimal('100.00'),
            'merchant': 'TestMerchant',
            'category': 'Food & Dining',
            'type': 'expense',
            'confidence': 0.85,
            'parser_used': 'hybrid'
        }
        mock_parser.return_value = mock_parser_instance
        
        processor = BatchSMSProcessor(user=self.user, use_llm=False)
        sms_messages = self._create_sms_batch(200)
        
        # Process batch
        result = processor.process_batch(sms_messages)
        
        self.assertTrue(result['success'])
        # Verify pending transactions list is not excessively large
        self.assertLessEqual(len(result['pending_transactions']), 200)
