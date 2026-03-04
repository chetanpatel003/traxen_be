"""
Unit tests for ParsingAnalytics and AnalyticsTracker
Tests analytics calculation and tracking
"""
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from decimal import Decimal
from sms_parser.models import ParsingAnalytics
from sms_parser.analytics_tracker import AnalyticsTracker


class AnalyticsTrackerTestCase(TestCase):
    """Test analytics tracking and calculation"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
    
    def test_record_successful_parse(self):
        """Test recording a successful parse"""
        analytics = AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.92,
            amount=Decimal('500.00'),
            auto_approved=True
        )
        
        self.assertEqual(analytics.total_sms, 1)
        self.assertEqual(analytics.successful_parses, 1)
        self.assertEqual(analytics.failed_parses, 0)
        self.assertEqual(analytics.auto_approved_count, 1)
        self.assertEqual(analytics.hybrid_count, 1)
    
    def test_record_failed_parse(self):
        """Test recording a failed parse"""
        analytics = AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=False,
            parser_used='hybrid',
            confidence=0.0,
            amount=Decimal('0.00'),
            auto_approved=False
        )
        
        self.assertEqual(analytics.total_sms, 1)
        self.assertEqual(analytics.successful_parses, 0)
        self.assertEqual(analytics.failed_parses, 1)
    
    def test_record_multiple_parses_same_day(self):
        """Test recording multiple parses on the same day"""
        # Record 3 successful parses
        for i in range(3):
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=True,
                parser_used='rule-based',
                confidence=0.85,
                amount=Decimal('100.00'),
                auto_approved=False
            )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        self.assertEqual(analytics.total_sms, 3)
        self.assertEqual(analytics.successful_parses, 3)
        self.assertEqual(analytics.rule_based_count, 3)
    
    def test_calculate_average_confidence(self):
        """Test average confidence calculation"""
        # Record parses with different confidence scores
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.90,
            amount=Decimal('100.00')
        )
        
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='llm',
            confidence=0.80,
            amount=Decimal('200.00')
        )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        # Average should be (0.90 + 0.80) / 2 = 0.85
        self.assertAlmostEqual(analytics.avg_confidence, 0.85, places=2)
    
    def test_parser_breakdown(self):
        """Test parser usage breakdown calculation"""
        # Record different parser types
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='rule-based',
            confidence=0.85,
            amount=Decimal('100.00')
        )
        
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='llm',
            confidence=0.90,
            amount=Decimal('200.00')
        )
        
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.88,
            amount=Decimal('300.00')
        )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        breakdown = analytics.get_parser_breakdown()
        
        # Each parser used once out of 3 total = 33.33%
        self.assertAlmostEqual(breakdown['rule_based'], 33.33, places=1)
        self.assertAlmostEqual(breakdown['llm'], 33.33, places=1)
        self.assertAlmostEqual(breakdown['hybrid'], 33.33, places=1)
    
    def test_success_rate_calculation(self):
        """Test success rate calculation"""
        # Record 3 successful and 1 failed
        for _ in range(3):
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=True,
                parser_used='hybrid',
                confidence=0.85,
                amount=Decimal('100.00')
            )
        
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=False,
            parser_used='hybrid',
            confidence=0.0,
            amount=Decimal('0.00')
        )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        # Success rate should be 3/4 = 75%
        self.assertEqual(analytics.get_success_rate(), 75.0)
    
    def test_get_aggregated_stats(self):
        """Test getting aggregated statistics"""
        today = timezone.now().date()
        
        # Create analytics for today
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.90,
            amount=Decimal('500.00')
        )
        
        # Get aggregated stats
        start_date = today - timedelta(days=7)
        stats = AnalyticsTracker.get_aggregated_stats(self.user, start_date, today)
        
        self.assertEqual(stats['total_sms'], 1)
        self.assertEqual(stats['successful_parses'], 1)
        self.assertEqual(stats['success_rate'], 100.0)
        self.assertEqual(stats['avg_confidence'], 0.90)
        self.assertEqual(stats['total_amount_parsed'], Decimal('500.00'))
    
    def test_get_trend_data(self):
        """Test getting trend data over time"""
        today = timezone.now().date()
        
        # Create analytics for today
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.85,
            amount=Decimal('100.00')
        )
        
        # Get trend data
        start_date = today - timedelta(days=7)
        trend_data = AnalyticsTracker.get_trend_data(self.user, start_date, today)
        
        self.assertIsInstance(trend_data, list)
        self.assertGreater(len(trend_data), 0)
        
        # Check structure of trend data
        if trend_data:
            self.assertIn('date', trend_data[0])
            self.assertIn('success_rate', trend_data[0])
    
    def test_total_amount_parsed(self):
        """Test total amount parsed calculation"""
        # Record multiple transactions
        amounts = [Decimal('100.00'), Decimal('250.00'), Decimal('150.00')]
        
        for amount in amounts:
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=True,
                parser_used='hybrid',
                confidence=0.85,
                amount=amount
            )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        # Total should be 500.00
        self.assertEqual(analytics.total_amount_parsed, Decimal('500.00'))
    
    def test_pending_review_count(self):
        """Test pending review count tracking"""
        # Record transactions with different approval status
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.70,
            amount=Decimal('100.00'),
            auto_approved=False
        )
        
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used='hybrid',
            confidence=0.92,
            amount=Decimal('200.00'),
            auto_approved=True
        )
        
        analytics = ParsingAnalytics.objects.get(
            user=self.user,
            date=timezone.now().date()
        )
        
        self.assertEqual(analytics.pending_review_count, 1)
        self.assertEqual(analytics.auto_approved_count, 1)
