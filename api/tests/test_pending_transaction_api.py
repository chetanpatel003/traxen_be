"""
Integration tests for PendingTransaction API endpoints
Tests CRUD operations and bulk actions
"""
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework import status
from decimal import Decimal
from sms_parser.models import PendingTransaction, SMSMessage
from transaction.models import Merchant, Category


class PendingTransactionAPITestCase(TestCase):
    """Test PendingTransaction API endpoints"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.client = APIClient()
        
        # Create test user
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        
        # Authenticate
        self.client.force_authenticate(user=self.user)
        
        # Create test data
        self.category = Category.objects.create(
            name='Food & Dining',
            is_expense=True
        )
        
        self.merchant = Merchant.objects.create(
            name='swiggy',
            display_name='Swiggy'
        )
        
        self.sms_message = SMSMessage.objects.create(
            user=self.user,
            sender='HDFCBK',
            message_body='Spent Rs.500 at SWIGGY',
            received_at=timezone.now()
        )
    
    def test_list_pending_transactions(self):
        """Test listing pending transactions"""
        # Create test pending transactions
        PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.85,
            parser_used='hybrid',
            status='pending'
        )
        
        response = self.client.get('/api/pending-transactions/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['amount'], '500.00')
    
    def test_retrieve_pending_transaction(self):
        """Test retrieving a single pending transaction"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.85,
            parser_used='hybrid',
            status='pending'
        )
        
        response = self.client.get(f'/api/pending-transactions/{pending.id}/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['amount'], '500.00')
        self.assertEqual(response.data['status'], 'pending')
    
    def test_approve_pending_transaction(self):
        """Test approving a pending transaction"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.75,
            parser_used='hybrid',
            status='pending'
        )
        
        response = self.client.post(
            f'/api/pending-transactions/{pending.id}/approve/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'approved')
        self.assertTrue(pending.user_verified)
    
    def test_reject_pending_transaction(self):
        """Test rejecting a pending transaction"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.55,
            parser_used='rule-based',
            status='pending'
        )
        
        response = self.client.post(
            f'/api/pending-transactions/{pending.id}/reject/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'rejected')
    
    def test_update_pending_transaction(self):
        """Test updating a pending transaction with corrections"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant_raw='SWIGGY BANGALORE',
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.70,
            parser_used='hybrid',
            status='pending'
        )
        
        # Update with corrections
        update_data = {
            'amount': '550.00',
            'merchant': self.merchant.id,
            'category': self.category.id,
            'status': 'edited'
        }
        
        response = self.client.patch(
            f'/api/pending-transactions/{pending.id}/',
            update_data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify changes
        pending.refresh_from_db()
        self.assertEqual(pending.amount, Decimal('550.00'))
        self.assertEqual(pending.status, 'edited')
    
    def test_bulk_approve(self):
        """Test bulk approving multiple pending transactions"""
        # Create multiple pending transactions
        pending_ids = []
        for i in range(3):
            pending = PendingTransaction.objects.create(
                user=self.user,
                sms_message=self.sms_message,
                amount=Decimal(f'{100 * (i + 1)}.00'),
                merchant=self.merchant,
                category=self.category,
                transaction_type='expense',
                date=timezone.now(),
                overall_confidence=0.85,
                parser_used='hybrid',
                status='pending'
            )
            pending_ids.append(pending.id)
        
        response = self.client.post(
            '/api/pending-transactions/bulk-approve/',
            {'ids': pending_ids},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify all are approved
        for pending_id in pending_ids:
            pending = PendingTransaction.objects.get(id=pending_id)
            self.assertEqual(pending.status, 'approved')
    
    def test_filter_by_status(self):
        """Test filtering pending transactions by status"""
        # Create transactions with different statuses
        PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('100.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.85,
            parser_used='hybrid',
            status='pending'
        )
        
        PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('200.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.85,
            parser_used='hybrid',
            status='approved'
        )
        
        # Filter for pending only
        response = self.client.get('/api/pending-transactions/?status=pending')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['status'], 'pending')
    
    def test_unauthorized_access(self):
        """Test that unauthenticated users cannot access"""
        self.client.force_authenticate(user=None)
        
        response = self.client.get('/api/pending-transactions/')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_user_isolation(self):
        """Test that users can only see their own pending transactions"""
        # Create another user
        other_user = User.objects.create_user(
            username='otheruser',
            email='other@example.com',
            password='testpass123'
        )
        
        # Create pending transaction for other user
        other_sms = SMSMessage.objects.create(
            user=other_user,
            sender='HDFCBK',
            message_body='Test',
            received_at=timezone.now()
        )
        
        PendingTransaction.objects.create(
            user=other_user,
            sms_message=other_sms,
            amount=Decimal('999.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.85,
            parser_used='hybrid',
            status='pending'
        )
        
        # Current user should not see other user's transactions
        response = self.client.get('/api/pending-transactions/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)
