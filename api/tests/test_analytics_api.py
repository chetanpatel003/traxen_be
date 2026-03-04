"""
Integration tests for Analytics API endpoints
Tests analytics retrieval and aggregation
"""
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from rest_framework.test import APIClient
from rest_framework import status
from decimal import Decimal
from sms_parser.models import ParsingAnalytics
from sms_parser.analytics_tracker import AnalyticsTracker


class AnalyticsAPITestCase(TestCase):
    """Test Analytics API endpoints"""
    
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
        
        # Create some analytics data
        today = timezone.now().date()
        
        for i in range(7):
            date = today - timedelta(days=i)
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=True,
                parser_used='hybrid',
                confidence=0.85,
                amount=Decimal('500.00'),
                auto_approved=True
            )
    
    def test_get_analytics_summary(self):
        """Test getting analytics summary"""
        response = self.client.get('/api/analytics/summary/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_sms', response.data)
        self.assertIn('success_rate', response.data)
        self.assertIn('avg_confidence', response.data)
    
    def test_get_analytics_with_date_range(self):
        """Test getting analytics for specific date range"""
        today = timezone.now().date()
        start_date = today - timedelta(days=7)
        
        response = self.client.get(
            f'/api/analytics/summary/?start_date={start_date}&end_date={today}'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreater(response.data['total_sms'], 0)
    
    def test_get_trend_data(self):
        """Test getting trend data over time"""
        today = timezone.now().date()
        start_date = today - timedelta(days=7)
        
        response = self.client.get(
            f'/api/analytics/trend/?start_date={start_date}&end_date={today}'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        self.assertGreater(len(response.data), 0)
    
    def test_get_parser_breakdown(self):
        """Test getting parser usage breakdown"""
        response = self.client.get('/api/analytics/parser-breakdown/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('rule_based', response.data)
        self.assertIn('llm', response.data)
        self.assertIn('hybrid', response.data)
    
    def test_get_daily_analytics(self):
        """Test getting analytics for a specific day"""
        today = timezone.now().date()
        
        response = self.client.get(f'/api/analytics/daily/?date={today}')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_sms', response.data)
        self.assertIn('successful_parses', response.data)
    
    def test_unauthorized_access(self):
        """Test that unauthenticated users cannot access"""
        self.client.force_authenticate(user=None)
        
        response = self.client.get('/api/analytics/summary/')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_user_isolation(self):
        """Test that users only see their own analytics"""
        # Create another user with analytics
        other_user = User.objects.create_user(
            username='otheruser',
            email='other@example.com',
            password='testpass123'
        )
        
        # Create analytics for other user
        for _ in range(10):
            AnalyticsTracker.record_parsing_event(
                user=other_user,
                success=True,
                parser_used='llm',
                confidence=0.90,
                amount=Decimal('1000.00'),
                auto_approved=True
            )
        
        # Current user should only see their own data
        response = self.client.get('/api/analytics/summary/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should be 7 from setUp, not 17 total
        self.assertLess(response.data['total_sms'], 10)
    
    def test_empty_analytics(self):
        """Test analytics endpoint with no data"""
        # Create new user with no analytics
        new_user = User.objects.create_user(
            username='newuser',
            email='new@example.com',
            password='testpass123'
        )
        
        self.client.force_authenticate(user=new_user)
        
        response = self.client.get('/api/analytics/summary/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_sms'], 0)
    
    def test_analytics_aggregation(self):
        """Test that analytics are properly aggregated"""
        # Record multiple events
        for _ in range(5):
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=True,
                parser_used='rule-based',
                confidence=0.75,
                amount=Decimal('200.00'),
                auto_approved=False
            )
        
        response = self.client.get('/api/analytics/summary/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should include both setUp data and new data
        self.assertGreater(response.data['total_sms'], 7)
