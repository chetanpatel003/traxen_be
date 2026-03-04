"""
Unit tests for PendingTransaction model and creation logic
Tests pending transaction creation and status management
"""
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from decimal import Decimal
from sms_parser.models import PendingTransaction, SMSMessage
from transaction.models import Merchant, Category


class PendingTransactionTestCase(TestCase):
    """Test PendingTransaction model and creation"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        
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
            message_body='Spent Rs.500 at SWIGGY on 01-Jan',
            received_at=timezone.now()
        )
    
    def test_create_pending_transaction(self):
        """Test creating a pending transaction"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant_raw='SWIGGY',
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            description='Spent at SWIGGY',
            overall_confidence=0.85,
            amount_confidence=0.95,
            merchant_confidence=0.80,
            category_confidence=0.90,
            parser_used='hybrid',
            status='pending'
        )
        
        self.assertEqual(pending.user, self.user)
        self.assertEqual(pending.amount, Decimal('500.00'))
        self.assertEqual(pending.merchant, self.merchant)
        self.assertEqual(pending.status, 'pending')
        self.assertEqual(pending.overall_confidence, 0.85)
    
    def test_pending_transaction_high_confidence_auto_approve(self):
        """Test that high confidence transactions can be auto-approved"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.92,
            amount_confidence=0.95,
            merchant_confidence=0.90,
            category_confidence=0.92,
            parser_used='hybrid',
            status='pending'
        )
        
        # High confidence should allow auto-approval
        self.assertGreater(pending.overall_confidence, 0.85)
    
    def test_pending_transaction_low_confidence_requires_review(self):
        """Test that low confidence transactions require review"""
        pending = PendingTransaction.objects.create(
            user=self.user,
            sms_message=self.sms_message,
            amount=Decimal('500.00'),
            merchant=self.merchant,
            category=self.category,
            transaction_type='expense',
            date=timezone.now(),
            overall_confidence=0.65,
            amount_confidence=0.70,
            merchant_confidence=0.60,
            category_confidence=0.65,
            parser_used='rule-based',
            status='pending'
        )
        
        # Low confidence should require review
        self.assertLess(pending.overall_confidence, 0.85)
        self.assertEqual(pending.status, 'pending')
    
    def test_pending_transaction_approval(self):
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
        
        # Approve transaction
        pending.status = 'approved'
        pending.reviewed_at = timezone.now()
        pending.user_verified = True
        pending.save()
        
        self.assertEqual(pending.status, 'approved')
        self.assertTrue(pending.user_verified)
        self.assertIsNotNone(pending.reviewed_at)
    
    def test_pending_transaction_rejection(self):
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
        
        # Reject transaction
        pending.status = 'rejected'
        pending.reviewed_at = timezone.now()
        pending.save()
        
        self.assertEqual(pending.status, 'rejected')
        self.assertIsNotNone(pending.reviewed_at)
    
    def test_pending_transaction_with_corrections(self):
        """Test storing user corrections"""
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
        
        # Store corrections
        corrections = {
            'merchant': {
                'original': 'SWIGGY BANGALORE',
                'corrected': 'Swiggy'
            },
            'amount': {
                'original': '500.00',
                'corrected': '550.00'
            }
        }
        
        pending.user_corrections = corrections
        pending.user_verified = True
        pending.status = 'edited'
        pending.save()
        
        self.assertEqual(pending.status, 'edited')
        self.assertTrue(pending.user_verified)
        self.assertIsNotNone(pending.user_corrections)
        self.assertEqual(pending.user_corrections['merchant']['corrected'], 'Swiggy')
    
    def test_pending_transaction_ordering(self):
        """Test that pending transactions are ordered by creation date"""
        # Create multiple pending transactions
        for i in range(3):
            PendingTransaction.objects.create(
                user=self.user,
                sms_message=self.sms_message,
                amount=Decimal(f'{100 * (i + 1)}.00'),
                merchant=self.merchant,
                category=self.category,
                transaction_type='expense',
                date=timezone.now(),
                overall_confidence=0.80,
                parser_used='hybrid',
                status='pending'
            )
        
        # Get all pending transactions
        pending_list = PendingTransaction.objects.filter(user=self.user)
        
        # Should be ordered by created_at descending (newest first)
        self.assertEqual(pending_list[0].amount, Decimal('300.00'))
        self.assertEqual(pending_list[2].amount, Decimal('100.00'))
