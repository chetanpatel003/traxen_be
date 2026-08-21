"""
Unit tests for MerchantLearningSystem
Tests learning from user corrections and applying learned mappings
"""
from django.test import TestCase
from django.contrib.auth.models import User
from sms_parser.learning_system import get_learning_system
from transaction.models import UserMerchantMapping, Merchant, Category


RAW_MERCHANT = 'SWIGGY BANGALORE'
# Mappings are stored AND looked up under the normalized merchant name, so that
# "SWIGGY BANGALORE" / "Swiggy Bangalore" resolve to the same mapping. Fixtures
# created directly via the ORM must therefore use the normalized form — going
# through record_correction() normalizes for you.
STORED_MERCHANT = Merchant.normalize_name(RAW_MERCHANT)   # 'swiggy bangalore'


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
        self.assertEqual(mapping.original_merchant, STORED_MERCHANT)  # stored normalized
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
            original_merchant=STORED_MERCHANT,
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
        
        # parsed_data carries pipeline STRINGS; the ORM objects come as *_obj.
        self.assertEqual(updated_data['merchant'], self.merchant.display_name)
        self.assertEqual(updated_data['merchant_obj'], self.merchant)
        self.assertEqual(updated_data['category'], self.category.name)
        self.assertEqual(updated_data['category_obj'], self.category)
        self.assertGreater(updated_data['confidence'], 0.7)
        self.assertTrue(updated_data.get('learning_applied'))
        self.assertTrue(updated_data.get('learning_auto_applied'))
    
    def test_apply_learned_mappings_without_auto_apply(self):
        """Test applying learned mappings without auto-apply"""
        # Create mapping without auto-apply
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant=STORED_MERCHANT,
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
        
        # The mapping is applied, but confidence is only boosted once the mapping
        # has been confirmed enough times to earn auto-apply.
        self.assertEqual(updated_data['merchant'], self.merchant.display_name)
        self.assertEqual(updated_data['confidence'], 0.7)   # unchanged
        self.assertTrue(updated_data.get('learning_applied'))
        self.assertFalse(updated_data.get('learning_auto_applied'))
    
    def test_get_confidence_boost(self):
        """Test getting confidence boost for learned merchant"""
        # Create mapping
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant=STORED_MERCHANT,
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=2,
            auto_apply=False
        )
        
        # Not yet auto-applying (2 confirmations) -> no boost is earned.
        self.assertEqual(
            self.learning_system.get_confidence_boost(
                user=self.user, sms_sender='HDFCBK', merchant_name=RAW_MERCHANT),
            0.0,
        )

        # Once it auto-applies, the boost kicks in.
        UserMerchantMapping.objects.filter(user=self.user).update(
            confirmation_count=3, auto_apply=True)
        self.assertGreater(
            self.learning_system.get_confidence_boost(
                user=self.user, sms_sender='HDFCBK', merchant_name=RAW_MERCHANT),
            0,
        )
    
    def test_record_then_apply_round_trip(self):
        """The real production path: corrections recorded through record_correction()
        must be found by apply_learned_mappings() — and casing must not matter."""
        for _ in range(3):                      # 3 confirmations -> auto-apply
            self.learning_system.record_correction(
                user=self.user,
                sms_sender='HDFCBK',
                original_merchant=RAW_MERCHANT,
                corrected_merchant=self.merchant,
                category=self.category
            )

        updated = self.learning_system.apply_learned_mappings(
            user=self.user,
            sms_sender='HDFCBK',
            parsed_data={'merchant': RAW_MERCHANT, 'amount': 500,
                         'type': 'expense', 'confidence': 0.7}
        )
        self.assertEqual(updated['merchant'], self.merchant.display_name)
        self.assertEqual(updated['merchant_obj'], self.merchant)
        self.assertGreater(updated['confidence'], 0.7)
        self.assertTrue(updated.get('learning_auto_applied'))

        # A different casing of the same merchant hits the SAME mapping.
        self.assertGreater(
            self.learning_system.get_confidence_boost(
                user=self.user, sms_sender='HDFCBK', merchant_name='Swiggy Bangalore'),
            0,
        )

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
