"""
Analytics tracking utilities for SMS parsing performance.
"""
from django.utils import timezone
from django.db.models import F
from decimal import Decimal
from .models import ParsingAnalytics


class AnalyticsTracker:
    """
    Tracks SMS parsing analytics on a daily basis per user.
    Aggregates statistics about parsing success, parser usage, and confidence scores.
    """
    
    @staticmethod
    def record_parsing_event(
        user,
        success: bool,
        parser_used: str,
        confidence: float = 0.0,
        amount: Decimal = Decimal('0.00'),
        auto_approved: bool = False
    ):
        """
        Record a single SMS parsing event in the analytics.
        
        Args:
            user: User object
            success: Whether parsing was successful
            parser_used: Parser type ('rule-based', 'llm', 'hybrid')
            confidence: Overall confidence score (0.0 to 1.0)
            amount: Transaction amount
            auto_approved: Whether transaction was auto-approved
        """
        today = timezone.now().date()
        
        # Get or create analytics record for today
        analytics, created = ParsingAnalytics.objects.get_or_create(
            user=user,
            date=today,
            defaults={
                'total_sms': 0,
                'successful_parses': 0,
                'failed_parses': 0,
                'rule_based_count': 0,
                'llm_count': 0,
                'hybrid_count': 0,
                'avg_confidence': 0.0,
                'total_amount_parsed': Decimal('0.00'),
                'auto_approved_count': 0,
                'pending_review_count': 0
            }
        )
        
        # Update total SMS count
        analytics.total_sms = F('total_sms') + 1
        
        # Update success/failure counts
        if success:
            analytics.successful_parses = F('successful_parses') + 1
            
            # Update parser breakdown
            if parser_used == 'rule-based':
                analytics.rule_based_count = F('rule_based_count') + 1
            elif parser_used == 'llm':
                analytics.llm_count = F('llm_count') + 1
            elif parser_used == 'hybrid':
                analytics.hybrid_count = F('hybrid_count') + 1
            
            # Update auto-approval counts
            if auto_approved:
                analytics.auto_approved_count = F('auto_approved_count') + 1
            else:
                analytics.pending_review_count = F('pending_review_count') + 1
            
            # Update amount
            analytics.total_amount_parsed = F('total_amount_parsed') + amount
        else:
            analytics.failed_parses = F('failed_parses') + 1
        
        # Save with F() expressions
        analytics.save(update_fields=[
            'total_sms',
            'successful_parses',
            'failed_parses',
            'rule_based_count',
            'llm_count',
            'hybrid_count',
            'auto_approved_count',
            'pending_review_count',
            'total_amount_parsed'
        ])
        
        # Refresh from database to get actual values
        analytics.refresh_from_db()
        
        # Calculate and update average confidence
        if analytics.successful_parses > 0:
            # Calculate weighted average confidence
            # We need to recalculate based on all successful parses
            # For simplicity, we'll use incremental average
            old_avg = analytics.avg_confidence
            old_count = analytics.successful_parses - 1
            
            if old_count > 0:
                # Incremental average formula: new_avg = (old_avg * old_count + new_value) / new_count
                new_avg = (old_avg * old_count + confidence) / analytics.successful_parses
            else:
                new_avg = confidence
            
            analytics.avg_confidence = new_avg
            analytics.save(update_fields=['avg_confidence'])
        
        return analytics
    
    @staticmethod
    def get_analytics_for_date_range(user, start_date, end_date):
        """
        Get analytics for a user within a date range.
        
        Args:
            user: User object
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            
        Returns:
            QuerySet of ParsingAnalytics objects
        """
        return ParsingAnalytics.objects.filter(
            user=user,
            date__gte=start_date,
            date__lte=end_date
        ).order_by('date')
    
    @staticmethod
    def get_aggregated_stats(user, start_date, end_date):
        """
        Get aggregated statistics for a user within a date range.
        
        Args:
            user: User object
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            
        Returns:
            Dictionary with aggregated statistics
        """
        from django.db.models import Sum, Avg
        
        analytics_qs = AnalyticsTracker.get_analytics_for_date_range(
            user, start_date, end_date
        )
        
        aggregates = analytics_qs.aggregate(
            total_sms=Sum('total_sms'),
            successful_parses=Sum('successful_parses'),
            failed_parses=Sum('failed_parses'),
            rule_based_count=Sum('rule_based_count'),
            llm_count=Sum('llm_count'),
            hybrid_count=Sum('hybrid_count'),
            avg_confidence=Avg('avg_confidence'),
            total_amount_parsed=Sum('total_amount_parsed'),
            auto_approved_count=Sum('auto_approved_count'),
            pending_review_count=Sum('pending_review_count')
        )
        
        # Calculate success rate
        total = aggregates.get('total_sms') or 0
        successful = aggregates.get('successful_parses') or 0
        success_rate = (successful / total * 100) if total > 0 else 0.0
        
        # Calculate parser breakdown percentages
        rule_based = aggregates.get('rule_based_count') or 0
        llm = aggregates.get('llm_count') or 0
        hybrid = aggregates.get('hybrid_count') or 0
        parser_total = rule_based + llm + hybrid
        
        parser_breakdown = {
            'rule_based': (rule_based / parser_total * 100) if parser_total > 0 else 0,
            'llm': (llm / parser_total * 100) if parser_total > 0 else 0,
            'hybrid': (hybrid / parser_total * 100) if parser_total > 0 else 0
        }
        
        return {
            'total_sms': total,
            'successful_parses': successful,
            'failed_parses': aggregates.get('failed_parses') or 0,
            'success_rate': round(success_rate, 2),
            'avg_confidence': round(aggregates.get('avg_confidence') or 0.0, 2),
            'total_amount_parsed': float(aggregates.get('total_amount_parsed') or 0),
            'auto_approved_count': aggregates.get('auto_approved_count') or 0,
            'pending_review_count': aggregates.get('pending_review_count') or 0,
            'parser_breakdown': parser_breakdown
        }
    
    @staticmethod
    def get_trend_data(user, start_date, end_date):
        """
        Get daily trend data for charts.
        
        Args:
            user: User object
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            
        Returns:
            List of dictionaries with date and success_rate
        """
        analytics_qs = AnalyticsTracker.get_analytics_for_date_range(
            user, start_date, end_date
        )
        
        trend_data = []
        for analytics in analytics_qs:
            trend_data.append({
                'date': analytics.date.isoformat(),
                'success_rate': round(analytics.get_success_rate(), 2),
                'total_sms': analytics.total_sms,
                'avg_confidence': round(analytics.avg_confidence, 2)
            })
        
        return trend_data
