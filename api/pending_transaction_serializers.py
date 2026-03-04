from rest_framework import serializers
from sms_parser.models import PendingTransaction, SMSMessage
from transaction.models import Merchant, Category
from api.serializers import CategorySerializer


class MerchantSerializer(serializers.ModelSerializer):
    """Serializer for Merchant model"""
    class Meta:
        model = Merchant
        fields = ['id', 'name', 'display_name', 'icon', 'category']


class SMSMessageSerializer(serializers.ModelSerializer):
    """Serializer for SMS Message"""
    class Meta:
        model = SMSMessage
        fields = ['id', 'sender', 'message_body', 'received_at']


class FieldConfidenceSerializer(serializers.Serializer):
    """Serializer for field-level confidence scores"""
    amount = serializers.FloatField()
    merchant = serializers.FloatField()
    category = serializers.FloatField()


class PendingTransactionSerializer(serializers.ModelSerializer):
    """
    Serializer for PendingTransaction with nested merchant and category details.
    Includes confidence scores for transparency.
    """
    # Nested read-only serializers
    merchant = MerchantSerializer(read_only=True)
    category = CategorySerializer(read_only=True)
    sms_message = SMSMessageSerializer(read_only=True)
    
    # Write-only fields for creating/updating
    merchant_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    category_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    
    # Computed fields
    field_confidence = serializers.SerializerMethodField()
    confidence_color = serializers.SerializerMethodField()
    
    class Meta:
        model = PendingTransaction
        fields = [
            'id',
            'user',
            'sms_message',
            'amount',
            'merchant',
            'merchant_id',
            'merchant_raw',
            'category',
            'category_id',
            'transaction_type',
            'date',
            'description',
            'overall_confidence',
            'amount_confidence',
            'merchant_confidence',
            'category_confidence',
            'field_confidence',
            'confidence_color',
            'parser_used',
            'status',
            'user_verified',
            'user_corrections',
            'created_at',
            'reviewed_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'user',
            'created_at',
            'updated_at',
            'parser_used',
        ]
    
    def get_field_confidence(self, obj):
        """Return field-level confidence scores"""
        return {
            'amount': obj.amount_confidence,
            'merchant': obj.merchant_confidence,
            'category': obj.category_confidence,
        }
    
    def get_confidence_color(self, obj):
        """Return color indicator based on overall confidence"""
        return obj.get_confidence_color()


class PendingTransactionListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing pending transactions.
    Includes only essential fields for performance.
    """
    merchant = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()
    confidence_score = serializers.SerializerMethodField()
    confidence_level = serializers.SerializerMethodField()
    raw_sms = serializers.SerializerMethodField()
    
    class Meta:
        model = PendingTransaction
        fields = [
            'id',
            'amount',
            'merchant',
            'category',
            'transaction_type',
            'date',
            'confidence_score',
            'confidence_level',
            'raw_sms',
            'status',
            'created_at',
        ]
    
    def get_merchant(self, obj):
        """Return merchant display name or raw name"""
        if obj.merchant:
            return obj.merchant.display_name
        return obj.merchant_raw or 'Unknown'
    
    def get_category(self, obj):
        """Return category name"""
        return obj.category.name if obj.category else 'Uncategorized'
    
    def get_confidence_score(self, obj):
        """Return overall confidence as percentage (0-100)"""
        # Confidence is stored as 0.0-1.0, convert to 0-100
        # If it's already > 1, it means it's on a different scale, normalize it
        confidence = obj.overall_confidence
        if confidence > 1.0:
            # Assume it's on a 0-10 scale, convert to 0-1 first
            confidence = confidence / 10.0
        return round(confidence * 100)
    
    def get_confidence_level(self, obj):
        """Return confidence level as string"""
        if obj.overall_confidence >= 0.8:
            return 'high'
        elif obj.overall_confidence >= 0.5:
            return 'medium'
        else:
            return 'low'
    
    def get_raw_sms(self, obj):
        """Return the raw SMS message body"""
        return obj.sms_message.message_body if obj.sms_message else ''


class PendingTransactionEditSerializer(serializers.ModelSerializer):
    """
    Serializer for editing pending transactions.
    Allows updating transaction details and records user corrections.
    """
    merchant_id = serializers.IntegerField(required=False, allow_null=True)
    category_id = serializers.IntegerField(required=True)
    
    class Meta:
        model = PendingTransaction
        fields = [
            'amount',
            'merchant_id',
            'merchant_raw',
            'category_id',
            'transaction_type',
            'date',
            'description',
            'user_corrections',
        ]
    
    def validate_amount(self, value):
        """Validate that amount is positive"""
        if value <= 0:
            raise serializers.ValidationError("Amount must be greater than 0")
        return value
    
    def validate_category_id(self, value):
        """Validate that category exists"""
        if not Category.objects.filter(id=value).exists():
            raise serializers.ValidationError("Category does not exist")
        return value
    
    def validate_merchant_id(self, value):
        """Validate that merchant exists if provided"""
        if value is not None and not Merchant.objects.filter(id=value).exists():
            raise serializers.ValidationError("Merchant does not exist")
        return value
    
    def update(self, instance, validated_data):
        """Update pending transaction and mark as edited"""
        # Track corrections
        corrections = []
        
        # Check what changed
        if 'amount' in validated_data and validated_data['amount'] != instance.amount:
            corrections.append({
                'field': 'amount',
                'original': str(instance.amount),
                'corrected': str(validated_data['amount'])
            })
        
        if 'merchant_raw' in validated_data and validated_data['merchant_raw'] != instance.merchant_raw:
            corrections.append({
                'field': 'merchant',
                'original': instance.merchant_raw,
                'corrected': validated_data['merchant_raw']
            })
        
        if 'category_id' in validated_data:
            category = Category.objects.get(id=validated_data['category_id'])
            if category != instance.category:
                corrections.append({
                    'field': 'category',
                    'original': instance.category.name if instance.category else None,
                    'corrected': category.name
                })
            validated_data['category'] = category
            del validated_data['category_id']
        
        if 'merchant_id' in validated_data:
            if validated_data['merchant_id']:
                merchant = Merchant.objects.get(id=validated_data['merchant_id'])
                validated_data['merchant'] = merchant
            else:
                validated_data['merchant'] = None
            del validated_data['merchant_id']
        
        # Store corrections
        if corrections:
            instance.user_corrections = corrections
            instance.user_verified = True
            instance.status = 'edited'
        
        # Update fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        
        instance.save()
        return instance


class BulkApproveSerializer(serializers.Serializer):
    """Serializer for bulk approval of pending transactions"""
    transaction_ids = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=1,
        help_text="List of pending transaction IDs to approve"
    )
    
    def validate_transaction_ids(self, value):
        """Validate that all transaction IDs exist and are pending"""
        user = self.context.get('user')
        if not user:
            raise serializers.ValidationError("User context required")
        
        # Check that all transactions exist and belong to user
        pending_txns = PendingTransaction.objects.filter(
            id__in=value,
            user=user,
            status='pending'
        )
        
        if pending_txns.count() != len(value):
            raise serializers.ValidationError(
                "Some transaction IDs are invalid or not in pending status"
            )
        
        return value
