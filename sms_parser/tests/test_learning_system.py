"""
Unit tests for MerchantLearningSystem
Tests learning from user corrections and applying learned mappings
"""
from django.test import TestCase
from django.contrib.auth.models import User
from sms_parser.learning_system import get_learning_system
from transaction.models import UserMerchantMapping, Merchant, Category


class LearningSystemTestCase(TestCase):
    """Test MerchantLearningSystem logic"""
    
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
        
        self.learning_system = get_learning_system()
    
    def test_record_correction_creates_mapping(self):
        """Test that recording a correction creates a mapping"""
        mapping = self.learning_system.record_correction(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category
        )
        
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping.user, self.user)
        self.assertEqual(mapping.sms_sender, 'HDFCBK')
        self.assertEqual(mapping.original_merchant, 'SWIGGY BANGALORE')
        self.assertEqual(mapping.corrected_merchant, self.merchant)
        self.assertEqual(mapping.category, self.category)
        self.assertEqual(mapping.confirmation_count, 1)
        self.assertFalse(mapping.auto_apply)
    
    def test_record_correction_increments_count(self):
        """Test that recording same correction increments count"""
        # First correction
        self.learning_system.record_correction(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category
        )
        
        # Second correction
        mapping = self.learning_system.record_correction(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category
        )
        
        self.assertEqual(mapping.confirmation_count, 2)
    
    def test_record_correction_enables_auto_apply(self):
        """Test that 3+ confirmations enable auto-apply"""
        # Record 3 corrections
        for _ in range(3):
            mapping = self.learning_system.record_correction(
                user=self.user,
                sms_sender='HDFCBK',
                original_merchant='SWIGGY BANGALORE',
                corrected_merchant=self.merchant,
                category=self.category
            )
        
        self.assertEqual(mapping.confirmation_count, 3)
        self.assertTrue(mapping.auto_apply)
    
    def test_apply_learned_mappings_with_auto_apply(self):
        """Test applying learned mappings with auto-apply enabled"""
        # Create mapping with auto-apply
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=3,
            auto_apply=True
        )
        
        parsed_data = {
            'merchant': 'SWIGGY BANGALORE',
            'amount': 500,
            'type': 'expense',
            'confidence': 0.7
        }
        
        updated_data = self.learning_system.apply_learned_mappings(
            user=self.user,
            sms_sender='HDFCBK',
            parsed_data=parsed_data
        )
        
        self.assertEqual(updated_data['merchant'], self.merchant)
        self.assertEqual(updated_data['category'], self.category)
        self.assertGreater(updated_data['confidence'], 0.7)
        self.assertTrue(updated_data.get('learning_applied'))
        self.assertTrue(updated_data.get('learning_auto_applied'))
    
    def test_apply_learned_mappings_without_auto_apply(self):
        """Test applying learned mappings without auto-apply"""
        # Create mapping without auto-apply
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=1,
            auto_apply=False
        )
        
        parsed_data = {
            'merchant': 'SWIGGY BANGALORE',
            'amount': 500,
            'type': 'expense',
            'confidence': 0.7
        }
        
        updated_data = self.learning_system.apply_learned_mappings(
            user=self.user,
            sms_sender='HDFCBK',
            parsed_data=parsed_data
        )
        
        # Should boost confidence but not auto-apply
        self.assertGreater(updated_data['confidence'], 0.7)
        self.assertTrue(updated_data.get('learning_applied'))
        self.assertFalse(updated_data.get('learning_auto_applied'))
    
    def test_get_confidence_boost(self):
        """Test getting confidence boost for learned merchant"""
        # Create mapping
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='SWIGGY BANGALORE',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=2,
            auto_apply=False
        )
        
        boost = self.learning_system.get_confidence_boost(
            user=self.user,
            sms_sender='HDFCBK',
            merchant_name='SWIGGY BANGALORE'
        )
        
        self.assertGreater(boost, 0)
    
    def test_get_user_mappings(self):
        """Test retrieving user mappings"""
        # Create multiple mappings
        for i in range(3):
            merchant = Merchant.objects.create(
                name=f'merchant{i}',
                display_name=f'Merchant {i}'
            )
            UserMerchantMapping.objects.create(
                user=self.user,
                sms_sender=f'SENDER{i}',
                original_merchant=f'ORIGINAL{i}',
                corrected_merchant=merchant,
                category=self.category,
                confirmation_count=1
            )
        
        mappings = self.learning_system.get_user_mappings(user=self.user)
        self.assertEqual(len(mappings), 3)
    
    def test_get_mapping_stats(self):
        """Test getting mapping statistics"""
        # Create mappings with different states
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='SENDER1',
            original_merchant='ORIGINAL1',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=3,
            auto_apply=True
        )
        
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='SENDER2',
            original_merchant='ORIGINAL2',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=1,
            auto_apply=False
        )
        
        stats = self.learning_system.get_mapping_stats(user=self.user)
        
        self.assertEqual(stats['total_mappings'], 2)
        self.assertEqual(stats['auto_apply_count'], 1)
        self.assertEqual(stats['pending_count'], 1)
        self.assertEqual(stats['total_confirmations'], 4)
