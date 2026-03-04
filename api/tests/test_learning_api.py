"""
Integration tests for Learning System API endpoints
Tests merchant mapping management and learning operations
"""
from django.test import TestCase
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework import status
from transaction.models import UserMerchantMapping, Merchant, Category


class LearningSystemAPITestCase(TestCase):
    """Test Learning System API endpoints"""
    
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
    
    def test_record_correction(self):
        """Test recording a merchant correction"""
        data = {
            'sms_sender': 'HDFCBK',
            'original_merchant': 'SWIGGY BANGALORE',
            'corrected_merchant': self.merchant.id,
            'category': self.category.id
        }
        
        response = self.client.post(
            '/api/learning/record-correction/',
            data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('confirmation_count', response.data)
        self.assertEqual(response.data['confirmation_count'], 1)
    
    def test_record_multiple_corrections(self):
        """Test recording same correction multiple times"""
        data = {
            'sms_sender': 'HDFCBK',
            'original_merchant': 'SWIGGY BANGALORE',
            'corrected_merchant': self.merchant.id,
            'category': self.category.id
        }
        
        # Record first time
        self.client.post('/api/learning/record-correction/', data, format='json')
        
        # Record second time
        response = self.client.post('/api/learning/record-correction/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['confirmation_count'], 2)
    
    def test_auto_apply_after_threshold(self):
        """Test that auto-apply is enabled after threshold"""
        data = {
            'sms_sender': 'HDFCBK',
            'original_merchant': 'SWIGGY BANGALORE',
            'corrected_merchant': self.merchant.id,
            'category': self.category.id
        }
        
        # Record 3 times to reach threshold
        for _ in range(3):
            response = self.client.post(
                '/api/learning/record-correction/',
                data,
                format='json'
            )
        
        self.assertEqual(response.data['confirmation_count'], 3)
        self.assertTrue(response.data['auto_apply'])
    
    def test_list_user_mappings(self):
        """Test listing user's merchant mappings"""
        # Create some mappings
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='swiggy bangalore',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=2
        )
        
        response = self.client.get('/api/learning/mappings/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['original_merchant'], 'swiggy bangalore')
    
    def test_get_mapping_stats(self):
        """Test getting mapping statistics"""
        # Create mappings with different states
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='SENDER1',
            original_merchant='merchant1',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=3,
            auto_apply=True
        )
        
        UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='SENDER2',
            original_merchant='merchant2',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=1,
            auto_apply=False
        )
        
        response = self.client.get('/api/learning/stats/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_mappings'], 2)
        self.assertEqual(response.data['auto_apply_count'], 1)
        self.assertEqual(response.data['pending_count'], 1)
    
    def test_delete_mapping(self):
        """Test deleting a merchant mapping"""
        mapping = UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='swiggy bangalore',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=1
        )
        
        response = self.client.delete(f'/api/learning/mappings/{mapping.id}/')
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(
            UserMerchantMapping.objects.filter(id=mapping.id).exists()
        )
    
    def test_toggle_auto_apply(self):
        """Test toggling auto-apply for a mapping"""
        mapping = UserMerchantMapping.objects.create(
            user=self.user,
            sms_sender='HDFCBK',
            original_merchant='swiggy bangalore',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=3,
            auto_apply=True
        )
        
        response = self.client.post(
            f'/api/learning/mappings/{mapping.id}/toggle-auto-apply/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify toggle
        mapping.refresh_from_db()
        self.assertFalse(mapping.auto_apply)
    
    def test_unauthorized_access(self):
        """Test that unauthenticated users cannot access"""
        self.client.force_authenticate(user=None)
        
        response = self.client.get('/api/learning/mappings/')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_user_isolation(self):
        """Test that users can only see their own mappings"""
        # Create another user
        other_user = User.objects.create_user(
            username='otheruser',
            email='other@example.com',
            password='testpass123'
        )
        
        # Create mapping for other user
        UserMerchantMapping.objects.create(
            user=other_user,
            sms_sender='HDFCBK',
            original_merchant='other merchant',
            corrected_merchant=self.merchant,
            category=self.category,
            confirmation_count=1
        )
        
        # Current user should not see other user's mappings
        response = self.client.get('/api/learning/mappings/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)
