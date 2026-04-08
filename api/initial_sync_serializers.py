"""
Serializers for Initial SMS Sync API endpoints
"""
from rest_framework import serializers
from sms_parser.models import PendingTransaction


class SMSMessageInputSerializer(serializers.Serializer):
    """Serializer for incoming SMS messages in batch"""
    # Accept both frontend formats
    sender = serializers.CharField(max_length=50, required=False)
    address = serializers.CharField(max_length=50, required=False)
    message = serializers.CharField(required=False)
    body = serializers.CharField(required=False)
    timestamp = serializers.DateTimeField(required=False)
    date = serializers.IntegerField(required=False)  # Unix timestamp in milliseconds
    
    def validate(self, data):
        """Ensure we have either sender or address, and either message or body"""
        # Normalize sender field
        if 'address' in data and 'sender' not in data:
            data['sender'] = data['address']
        elif 'sender' not in data and 'address' not in data:
            raise serializers.ValidationError("Either 'sender' or 'address' is required")
        
        # Normalize message field
        if 'body' in data and 'message' not in data:
            data['message'] = data['body']
        elif 'message' not in data and 'body' not in data:
            raise serializers.ValidationError("Either 'message' or 'body' is required")
        
        # Normalize timestamp field
        if 'date' in data and 'timestamp' not in data:
            # Convert Unix timestamp (milliseconds) to datetime
            from datetime import datetime
            data['timestamp'] = datetime.fromtimestamp(data['date'] / 1000)
        elif 'timestamp' not in data and 'date' not in data:
            raise serializers.ValidationError("Either 'timestamp' or 'date' is required")
        
        return data


class InitialSyncRequestSerializer(serializers.Serializer):
    """Serializer for initial sync request"""
    user_id = serializers.IntegerField(required=False)  # ignored — user comes from auth token
    sms_messages = SMSMessageInputSerializer(many=True)
    is_initial_sync = serializers.BooleanField(default=True)


class PendingTransactionOutputSerializer(serializers.ModelSerializer):
    """Serializer for pending transaction output"""
    merchant = serializers.CharField(source='merchant_raw', allow_null=True)
    category = serializers.CharField(source='category.name', allow_null=True)
    confidence = serializers.FloatField(source='overall_confidence')
    
    class Meta:
        model = PendingTransaction
        fields = ['id', 'amount', 'merchant', 'category', 'transaction_type', 
                  'date', 'confidence', 'amount_confidence', 'merchant_confidence', 
                  'category_confidence']


class InitialSyncResponseSerializer(serializers.Serializer):
    """Serializer for initial sync response"""
    success = serializers.BooleanField()
    results = serializers.DictField()
    pending_transactions = PendingTransactionOutputSerializer(many=True)


class InitialSyncStatusSerializer(serializers.Serializer):
    """Serializer for initial sync status response"""
    sync_completed = serializers.BooleanField()
    sync_timestamp = serializers.DateTimeField(allow_null=True)
    transaction_count = serializers.IntegerField()
    account_age_days = serializers.IntegerField()


class MarkSyncCompleteRequestSerializer(serializers.Serializer):
    """Serializer for marking sync complete request"""
    user_id = serializers.IntegerField()
    transaction_count = serializers.IntegerField()


class MarkSyncCompleteResponseSerializer(serializers.Serializer):
    """Serializer for marking sync complete response"""
    success = serializers.BooleanField()
    message = serializers.CharField()
