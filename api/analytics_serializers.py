"""
Serializers for SMS parsing analytics.
"""
from rest_framework import serializers
from sms_parser.models import ParsingAnalytics


class ParsingAnalyticsSerializer(serializers.ModelSerializer):
    """Serializer for ParsingAnalytics model"""
    
    success_rate = serializers.SerializerMethodField()
    parser_breakdown = serializers.SerializerMethodField()
    
    class Meta:
        model = ParsingAnalytics
        fields = [
            'id',
            'date',
            'total_sms',
            'successful_parses',
            'failed_parses',
            'success_rate',
            'rule_based_count',
            'llm_count',
            'hybrid_count',
            'parser_breakdown',
            'avg_confidence',
            'total_amount_parsed',
            'auto_approved_count',
            'pending_review_count',
            'created_at',
            'updated_at'
        ]
        read_only_fields = fields
    
    def get_success_rate(self, obj):
        """Calculate success rate percentage"""
        return round(obj.get_success_rate(), 2)
    
    def get_parser_breakdown(self, obj):
        """Get parser usage breakdown as percentages"""
        breakdown = obj.get_parser_breakdown()
        return {
            'rule_based': round(breakdown['rule_based'], 2),
            'llm': round(breakdown['llm'], 2),
            'hybrid': round(breakdown['hybrid'], 2)
        }


class AnalyticsSummarySerializer(serializers.Serializer):
    """Serializer for aggregated analytics summary"""
    
    total_sms = serializers.IntegerField()
    successful_parses = serializers.IntegerField()
    failed_parses = serializers.IntegerField()
    success_rate = serializers.FloatField()
    avg_confidence = serializers.FloatField()
    total_amount_parsed = serializers.FloatField()
    auto_approved_count = serializers.IntegerField()
    pending_review_count = serializers.IntegerField()
    parser_breakdown = serializers.DictField()


class TrendDataSerializer(serializers.Serializer):
    """Serializer for trend data points"""
    
    date = serializers.DateField()
    success_rate = serializers.FloatField()
    total_sms = serializers.IntegerField()
    avg_confidence = serializers.FloatField()


class TopMerchantSerializer(serializers.Serializer):
    """Serializer for top merchant statistics"""
    
    merchant_name = serializers.CharField()
    transaction_count = serializers.IntegerField()
    avg_confidence = serializers.FloatField()
    total_amount = serializers.FloatField()
