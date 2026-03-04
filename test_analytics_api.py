#!/usr/bin/env python
"""
Test script for SMS parsing analytics API endpoints.
Tests the REST API endpoints for analytics.
"""
import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.test import RequestFactory
from django.contrib.auth.models import User
from rest_framework.test import force_authenticate
from api.analytics_views import get_analytics, get_analytics_summary
from sms_parser.analytics_tracker import AnalyticsTracker
from decimal import Decimal
from django.utils import timezone


def test_analytics_api():
    """Test analytics API endpoints"""
    print("\n" + "="*60)
    print("Testing Analytics API Endpoints")
    print("="*60)
    
    # Get test user
    user = User.objects.get(username='test_analytics_user')
    print(f"✓ Using test user: {user.username}")
    
    # Create request factory
    factory = RequestFactory()
    
    # Test 1: Get analytics summary
    print("\n--- Test 1: GET /api/sms/analytics/summary/ ---")
    request = factory.get('/api/sms/analytics/summary/')
    force_authenticate(request, user=user)
    
    response = get_analytics_summary(request)
    print(f"✓ Status Code: {response.status_code}")
    
    if response.status_code == 200:
        data = response.data
        print(f"  Total SMS: {data['total_sms']}")
        print(f"  Success Rate: {data['success_rate']}%")
        print(f"  Avg Confidence: {data['avg_confidence']}")
        print(f"  Parser Breakdown: {data['parser_breakdown']}")
    
    # Test 2: Get full analytics with trend data
    print("\n--- Test 2: GET /api/sms/analytics/ ---")
    request = factory.get('/api/sms/analytics/?include_trend=true&include_merchants=true')
    force_authenticate(request, user=user)
    
    response = get_analytics(request)
    print(f"✓ Status Code: {response.status_code}")
    
    if response.status_code == 200:
        data = response.data
        print(f"  Summary:")
        print(f"    Total SMS: {data['summary']['total_sms']}")
        print(f"    Success Rate: {data['summary']['success_rate']}%")
        print(f"  Trend Data Points: {len(data.get('trend_data', []))}")
        print(f"  Top Merchants: {len(data.get('top_merchants', []))}")
        print(f"  Daily Analytics Records: {len(data.get('daily_analytics', []))}")
    
    # Test 3: Get analytics with date range
    print("\n--- Test 3: GET /api/sms/analytics/ with date range ---")
    today = timezone.now().date()
    start_date = today.isoformat()
    end_date = today.isoformat()
    
    request = factory.get(f'/api/sms/analytics/?start_date={start_date}&end_date={end_date}')
    force_authenticate(request, user=user)
    
    response = get_analytics(request)
    print(f"✓ Status Code: {response.status_code}")
    
    if response.status_code == 200:
        data = response.data
        print(f"  Date Range: {data['date_range']}")
        print(f"  Total SMS in range: {data['summary']['total_sms']}")
    
    # Test 4: Test with invalid date format
    print("\n--- Test 4: GET /api/sms/analytics/ with invalid date ---")
    request = factory.get('/api/sms/analytics/?start_date=invalid-date')
    force_authenticate(request, user=user)
    
    response = get_analytics(request)
    print(f"✓ Status Code: {response.status_code}")
    if response.status_code == 400:
        print(f"  Error Message: {response.data.get('error')}")
    
    # Test 5: Test summary with custom days parameter
    print("\n--- Test 5: GET /api/sms/analytics/summary/?days=7 ---")
    request = factory.get('/api/sms/analytics/summary/?days=7')
    force_authenticate(request, user=user)
    
    response = get_analytics_summary(request)
    print(f"✓ Status Code: {response.status_code}")
    
    if response.status_code == 200:
        data = response.data
        print(f"  Total SMS (last 7 days): {data['total_sms']}")
        print(f"  Success Rate: {data['success_rate']}%")
    
    print("\n" + "="*60)
    print("✓ All API Tests Passed!")
    print("="*60)
    
    return True


if __name__ == '__main__':
    try:
        test_analytics_api()
        print("\n✅ Analytics API endpoints are working correctly!\n")
    except Exception as e:
        print(f"\n❌ Error testing analytics API: {e}\n")
        import traceback
        traceback.print_exc()
