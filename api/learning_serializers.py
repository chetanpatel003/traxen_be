"""
Serializers for Merchant Learning System API
"""

from rest_framework import serializers
from transaction.models import UserMerchantMapping, Merchant, Category


class MerchantSerializer(serializers.ModelSerializer):
    """Serializer for Merchant model"""
    
    class Meta:
        model = Merchant
        fields = ['id', 'name', 'display_name', 'icon']


class CategorySerializer(serializers.ModelSerializer):
    """Serializer for Category model"""
    
    class Meta:
        model = Category
        fields = ['id', 'name', 'icon', 'is_expense']


class UserMerchantMappingSerializer(serializers.ModelSerializer):
    """Serializer for UserMerchantMapping model"""
    
    corrected_merchant = MerchantSerializer(read_only=True)
    category = CategorySerializer(read_only=True)
    
    class Meta:
        model = UserMerchantMapping
        fields = [
            'id',
            'sms_sender',
            'original_merchant',
            'corrected_merchant',
            'category',
            'confirmation_count',
            'auto_apply',
            'last_confirmed',
            'created_at'
        ]
        read_only_fields = [
            'id',
            'confirmation_count',
            'auto_apply',
            'last_confirmed',
            'created_at'
        ]


class RecordCorrectionSerializer(serializers.Serializer):
    """Serializer for recording a user correction"""
    
    sms_sender = serializers.CharField(
        max_length=50,
        required=True,
        help_text="SMS sender identifier (e.g., bank code)"
    )
    original_merchant = serializers.CharField(
        max_length=200,
        required=True,
        help_text="Original merchant name from SMS"
    )
    corrected_merchant_id = serializers.IntegerField(
        required=True,
        help_text="ID of the corrected merchant"
    )
    category_id = serializers.IntegerField(
        required=True,
        help_text="ID of the preferred category"
    )
    
    def validate_corrected_merchant_id(self, value):
        """Validate that merchant exists"""
        try:
            Merchant.objects.get(id=value)
        except Merchant.DoesNotExist:
            raise serializers.ValidationError("Merchant not found")
        return value
    
    def validate_category_id(self, value):
        """Validate that category exists"""
        try:
            Category.objects.get(id=value)
        except Category.DoesNotExist:
            raise serializers.ValidationError("Category not found")
        return value


class MappingStatsSerializer(serializers.Serializer):
    """Serializer for mapping statistics"""
    
    total_mappings = serializers.IntegerField()
    auto_apply_count = serializers.IntegerField()
    pending_count = serializers.IntegerField()
    total_confirmations = serializers.IntegerField()
    top_mappings = serializers.ListField(
        child=serializers.DictField()
    )
