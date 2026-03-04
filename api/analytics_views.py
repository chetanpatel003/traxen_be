"""
API views for SMS parsing analytics.
"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import datetime, timedelta
from django.db.models import Count, Avg, Sum

from sms_parser.models import ParsingAnalytics, PendingTransaction
from sms_parser.analytics_tracker import AnalyticsTracker
from transaction.models import Transaction
from .analytics_serializers import (
    ParsingAnalyticsSerializer,
    AnalyticsSummarySerializer,
    TrendDataSerializer,
    TopMerchantSerializer
)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_analytics(request):
    """
    Get SMS parsing analytics for the authenticated user.
    
    Query Parameters:
        - start_date: Start date (YYYY-MM-DD) - defaults to 30 days ago
        - end_date: End date (YYYY-MM-DD) - defaults to today
        - include_trend: Include trend data for charts (true/false) - defaults to true
        - include_merchants: Include top merchants (true/false) - defaults to true
    
    Returns:
        {
            "summary": {
                "total_sms": 247,
                "successful_parses": 220,
                "failed_parses": 27,
                "success_rate": 89.07,
                "avg_confidence": 0.84,
                "total_amount_parsed": 125000.00,
                "auto_approved_count": 180,
                "pending_review_count": 40,
                "parser_breakdown": {
                    "rule_based": 65.0,
                    "llm": 20.0,
                    "hybrid": 15.0
                }
            },
            "trend_data": [
                {
                    "date": "2024-01-01",
                    "success_rate": 85.5,
                    "total_sms": 10,
                    "avg_confidence": 0.82
                },
                ...
            ],
            "top_merchants": [
                {
                    "merchant_name": "Swiggy",
                    "transaction_count": 45,
                    "avg_confidence": 0.92,
                    "total_amount": 12500.00
                },
                ...
            ],
            "daily_analytics": [
                {
                    "id": 1,
                    "date": "2024-01-01",
                    "total_sms": 10,
                    "successful_parses": 9,
                    "failed_parses": 1,
                    ...
                },
                ...
            ]
        }
    """
    user = request.user
    
    # Parse query parameters
    end_date_str = request.GET.get('end_date')
    start_date_str = request.GET.get('start_date')
    include_trend = request.GET.get('include_trend', 'true').lower() == 'true'
    include_merchants = request.GET.get('include_merchants', 'true').lower() == 'true'
    
    # Set default date range (last 30 days)
    if end_date_str:
        try:
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Invalid end_date format. Use YYYY-MM-DD'},
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        end_date = timezone.now().date()
    
    if start_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Invalid start_date format. Use YYYY-MM-DD'},
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        start_date = end_date - timedelta(days=30)
    
    # Validate date range
    if start_date > end_date:
        return Response(
            {'error': 'start_date must be before or equal to end_date'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    # Get aggregated summary statistics
    summary_stats = AnalyticsTracker.get_aggregated_stats(user, start_date, end_date)
    summary_serializer = AnalyticsSummarySerializer(summary_stats)
    
    response_data = {
        'summary': summary_serializer.data,
        'date_range': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat()
        }
    }
    
    # Get trend data if requested
    if include_trend:
        trend_data = AnalyticsTracker.get_trend_data(user, start_date, end_date)
        response_data['trend_data'] = trend_data
    
    # Get top merchants if requested
    if include_merchants:
        top_merchants = get_top_merchants(user, start_date, end_date)
        merchant_serializer = TopMerchantSerializer(top_merchants, many=True)
        response_data['top_merchants'] = merchant_serializer.data
    
    # Get daily analytics breakdown
    daily_analytics = ParsingAnalytics.objects.filter(
        user=user,
        date__gte=start_date,
        date__lte=end_date
    ).order_by('-date')
    
    daily_serializer = ParsingAnalyticsSerializer(daily_analytics, many=True)
    response_data['daily_analytics'] = daily_serializer.data
    
    return Response(response_data, status=status.HTTP_200_OK)


def get_top_merchants(user, start_date, end_date):
    """
    Get top merchants by transaction count within date range.
    
    Args:
        user: User object
        start_date: Start date
        end_date: End date
        
    Returns:
        List of dictionaries with merchant statistics
    """
    # Get transactions from both approved pending transactions and regular transactions
    # within the date range
    
    # Get approved pending transactions
    pending_merchants = PendingTransaction.objects.filter(
        user=user,
        status='approved',
        date__gte=start_date,
        date__lte=end_date,
        merchant__isnull=False
    ).values(
        'merchant__display_name'
    ).annotate(
        transaction_count=Count('id'),
        avg_confidence=Avg('overall_confidence'),
        total_amount=Sum('amount')
    ).order_by('-transaction_count')[:10]
    
    # Get regular transactions (auto-created)
    regular_merchants = Transaction.objects.filter(
        user=user,
        date__gte=start_date,
        date__lte=end_date,
        merchant__isnull=False,
        is_auto=True
    ).values(
        'merchant__display_name'
    ).annotate(
        transaction_count=Count('id'),
        total_amount=Sum('amount')
    ).order_by('-transaction_count')[:10]
    
    # Combine and aggregate results
    merchant_stats = {}
    
    for item in pending_merchants:
        merchant_name = item['merchant__display_name']
        merchant_stats[merchant_name] = {
            'merchant_name': merchant_name,
            'transaction_count': item['transaction_count'],
            'avg_confidence': float(item['avg_confidence'] or 0.0),
            'total_amount': float(item['total_amount'] or 0.0)
        }
    
    for item in regular_merchants:
        merchant_name = item['merchant__display_name']
        if merchant_name in merchant_stats:
            merchant_stats[merchant_name]['transaction_count'] += item['transaction_count']
            merchant_stats[merchant_name]['total_amount'] += float(item['total_amount'] or 0.0)
        else:
            merchant_stats[merchant_name] = {
                'merchant_name': merchant_name,
                'transaction_count': item['transaction_count'],
                'avg_confidence': 0.85,  # Default for regular transactions
                'total_amount': float(item['total_amount'] or 0.0)
            }
    
    # Sort by transaction count and return top 10
    top_merchants = sorted(
        merchant_stats.values(),
        key=lambda x: x['transaction_count'],
        reverse=True
    )[:10]
    
    return top_merchants


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_analytics_summary(request):
    """
    Get a quick summary of analytics for the authenticated user.
    Returns only the summary statistics without detailed breakdowns.
    
    Query Parameters:
        - days: Number of days to look back (default: 30)
    
    Returns:
        {
            "total_sms": 247,
            "successful_parses": 220,
            "failed_parses": 27,
            "success_rate": 89.07,
            "avg_confidence": 0.84,
            "total_amount_parsed": 125000.00,
            "auto_approved_count": 180,
            "pending_review_count": 40,
            "parser_breakdown": {
                "rule_based": 65.0,
                "llm": 20.0,
                "hybrid": 15.0
            }
        }
    """
    user = request.user
    
    # Parse days parameter
    try:
        days = int(request.GET.get('days', 30))
        if days < 1:
            days = 30
    except ValueError:
        days = 30
    
    # Calculate date range
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days)
    
    # Get aggregated statistics
    summary_stats = AnalyticsTracker.get_aggregated_stats(user, start_date, end_date)
    serializer = AnalyticsSummarySerializer(summary_stats)
    
    return Response(serializer.data, status=status.HTTP_200_OK)
