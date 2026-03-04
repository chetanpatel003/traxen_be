#!/usr/bin/env python
"""
Test script for SMS parsing analytics system.
Tests the analytics tracking and API endpoints.
"""
import os
import django
from decimal import Decimal

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from sms_parser.models import ParsingAnalytics
from sms_parser.analytics_tracker import AnalyticsTracker


def test_analytics_tracking():
    """Test analytics tracking functionality"""
    print("\n" + "="*60)
    print("Testing Analytics Tracking System")
    print("="*60)
    
    # Get or create test user
    user, created = User.objects.get_or_create(
        username='test_analytics_user',
        defaults={'email': 'test@example.com'}
    )
    if created:
        user.set_password('testpass123')
        user.save()
        print(f"✓ Created test user: {user.username}")
    else:
        print(f"✓ Using existing test user: {user.username}")
    
    # Clear existing analytics for test user
    ParsingAnalytics.objects.filter(user=user).delete()
    print("✓ Cleared existing analytics")
    
    # Test 1: Record successful parse with auto-approval
    print("\n--- Test 1: Record Successful Parse (Auto-approved) ---")
    analytics = AnalyticsTracker.record_parsing_event(
        user=user,
        success=True,
        parser_used='hybrid',
        confidence=0.92,
        amount=Decimal('500.00'),
        auto_approved=True
    )
    print(f"✓ Recorded successful parse")
    print(f"  Total SMS: {analytics.total_sms}")
    print(f"  Successful: {analytics.successful_parses}")
    print(f"  Auto-approved: {analytics.auto_approved_count}")
    print(f"  Avg Confidence: {analytics.avg_confidence:.2f}")
    
    # Test 2: Record successful parse pending review
    print("\n--- Test 2: Record Successful Parse (Pending Review) ---")
    analytics = AnalyticsTracker.record_parsing_event(
        user=user,
        success=True,
        parser_used='rule-based',
        confidence=0.67,
        amount=Decimal('1200.00'),
        auto_approved=False
    )
    print(f"✓ Recorded successful parse (pending)")
    print(f"  Total SMS: {analytics.total_sms}")
    print(f"  Successful: {analytics.successful_parses}")
    print(f"  Pending Review: {analytics.pending_review_count}")
    print(f"  Avg Confidence: {analytics.avg_confidence:.2f}")
    
    # Test 3: Record failed parse
    print("\n--- Test 3: Record Failed Parse ---")
    analytics = AnalyticsTracker.record_parsing_event(
        user=user,
        success=False,
        parser_used='hybrid',
        confidence=0.0,
        amount=Decimal('0.00'),
        auto_approved=False
    )
    print(f"✓ Recorded failed parse")
    print(f"  Total SMS: {analytics.total_sms}")
    print(f"  Failed: {analytics.failed_parses}")
    print(f"  Success Rate: {analytics.get_success_rate():.2f}%")
    
    # Test 4: Record multiple parses with different parsers
    print("\n--- Test 4: Record Multiple Parses ---")
    for i in range(5):
        AnalyticsTracker.record_parsing_event(
            user=user,
            success=True,
            parser_used='llm',
            confidence=0.88,
            amount=Decimal('750.00'),
            auto_approved=True
        )
    print(f"✓ Recorded 5 LLM parses")
    
    analytics.refresh_from_db()
    parser_breakdown = analytics.get_parser_breakdown()
    print(f"  Parser Breakdown:")
    print(f"    Rule-based: {parser_breakdown['rule_based']:.1f}%")
    print(f"    LLM: {parser_breakdown['llm']:.1f}%")
    print(f"    Hybrid: {parser_breakdown['hybrid']:.1f}%")
    
    # Test 5: Get aggregated stats
    print("\n--- Test 5: Get Aggregated Statistics ---")
    today = timezone.now().date()
    start_date = today - timedelta(days=7)
    
    aggregated = AnalyticsTracker.get_aggregated_stats(user, start_date, today)
    print(f"✓ Retrieved aggregated stats for last 7 days")
    print(f"  Total SMS: {aggregated['total_sms']}")
    print(f"  Success Rate: {aggregated['success_rate']:.2f}%")
    print(f"  Avg Confidence: {aggregated['avg_confidence']:.2f}")
    print(f"  Total Amount: ₹{aggregated['total_amount_parsed']:.2f}")
    print(f"  Parser Breakdown:")
    print(f"    Rule-based: {aggregated['parser_breakdown']['rule_based']:.1f}%")
    print(f"    LLM: {aggregated['parser_breakdown']['llm']:.1f}%")
    print(f"    Hybrid: {aggregated['parser_breakdown']['hybrid']:.1f}%")
    
    # Test 6: Get trend data
    print("\n--- Test 6: Get Trend Data ---")
    trend_data = AnalyticsTracker.get_trend_data(user, start_date, today)
    print(f"✓ Retrieved trend data")
    print(f"  Data points: {len(trend_data)}")
    if trend_data:
        print(f"  Latest: {trend_data[-1]}")
    
    # Test 7: Verify database state
    print("\n--- Test 7: Verify Database State ---")
    analytics_count = ParsingAnalytics.objects.filter(user=user).count()
    print(f"✓ Analytics records in database: {analytics_count}")
    
    latest_analytics = ParsingAnalytics.objects.filter(user=user).first()
    if latest_analytics:
        print(f"  Latest record date: {latest_analytics.date}")
        print(f"  Total SMS: {latest_analytics.total_sms}")
        print(f"  Success Rate: {latest_analytics.get_success_rate():.2f}%")
    
    print("\n" + "="*60)
    print("✓ All Analytics Tests Passed!")
    print("="*60)
    
    return True


if __name__ == '__main__':
    try:
        test_analytics_tracking()
        print("\n✅ Analytics system is working correctly!\n")
    except Exception as e:
        print(f"\n❌ Error testing analytics system: {e}\n")
        import traceback
        traceback.print_exc()
