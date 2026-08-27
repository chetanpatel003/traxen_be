"""
API views for Initial SMS Sync feature
"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import datetime, timedelta

from account.models import UserProfile, Account
from sms_parser.models import SMSMessage, PendingTransaction
from transaction.models import Transaction, Merchant, Category
from .initial_sync_serializers import (
    InitialSyncRequestSerializer,
    InitialSyncResponseSerializer,
    InitialSyncStatusSerializer,
    MarkSyncCompleteRequestSerializer,
    MarkSyncCompleteResponseSerializer,
    PendingTransactionOutputSerializer
)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def initial_sync_view(request):
    """
    Handle initial 3-month SMS sync with optimized batch processing

    The window is set by the client (services/initialSyncService.js: SYNC_WINDOW_DAYS);
    nothing here enforces it. This endpoint processes whatever batch it is given.
    
    POST /api/sms/initial-sync/
    
    Request body:
    {
        "user_id": 123,
        "sms_messages": [
            {
                "sender": "HDFC-BANK",
                "message": "Rs.750 debited...",
                "timestamp": "2026-01-15T10:30:00Z"
            }
        ],
        "is_initial_sync": true
    }
    
    Response:
    {
        "success": true,
        "results": {
            "total_sms": 150,
            "successful": 142,
            "failed": 8,
            "duplicates": 0,
            "pending_review": 142,
            "processing_time": 12.5
        },
        "pending_transactions": [...]
    }
    """
    # Validate request data
    serializer = InitialSyncRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {'error': 'Invalid request data', 'details': serializer.errors},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    validated_data = serializer.validated_data
    sms_messages = validated_data['sms_messages']
    is_initial_sync = validated_data.get('is_initial_sync', True)

    user = request.user
    
    # Get or create user profile
    profile, created = UserProfile.objects.get_or_create(user=user)
    
    # Check if initial sync already completed
    if is_initial_sync and profile.initial_sync_completed:
        return Response(
            {
                'success': False,
                'error': 'Initial sync already completed',
                'sync_timestamp': profile.initial_sync_timestamp.isoformat() if profile.initial_sync_timestamp else None
            },
            status=status.HTTP_400_BAD_REQUEST
        )
    
    # Auto-discover and create accounts from SMS batch before processing
    from account.account_discovery import AccountDiscovery
    discovery = AccountDiscovery(user=user)
    discovery.discover_accounts_from_sms_batch(sms_messages)

    # Use optimized batch processor
    from sms_parser.batch_processor import create_batch_processor
    from django.conf import settings

    use_llm = getattr(settings, 'USE_LLM_PARSER', False)
    processor = create_batch_processor(user=user, use_llm=use_llm)

    # Process SMS messages in batches
    result = processor.process_batch(sms_messages)
    
    # Check if processing was successful
    if not result['success']:
        return Response(
            {'error': result.get('error', 'Processing failed'), 'stats': result.get('stats', {})},
            status=status.HTTP_429_TOO_MANY_REQUESTS if 'rate limit' in result.get('error', '').lower() else status.HTTP_500_INTERNAL_SERVER_ERROR
        )
    
    # Get pending transactions from result
    pending_transactions_list = result['pending_transactions']
    stats = result['stats']
    
    # Serialize pending transactions
    pending_serializer = PendingTransactionOutputSerializer(
        pending_transactions_list,
        many=True
    )
    
    # Return response with detailed stats
    response_data = {
        'success': True,
        'results': {
            'total_sms': stats['total'],
            'successful': stats['successful'],
            'failed': stats['failed'],
            'duplicates': stats['duplicates'],
            'pending_review': stats['pending_review'],
            'processing_time': stats['processing_time']
        },
        'pending_transactions': pending_serializer.data
    }
    
    return Response(response_data, status=status.HTTP_200_OK)


@api_view(['GET'])
def initial_sync_status_view(request):
    """
    Check if initial sync has been completed for a user
    
    GET /api/sms/initial-sync-status/?user_id=123
    
    Response:
    {
        "sync_completed": true,
        "sync_timestamp": "2026-01-17T14:30:00Z",
        "transaction_count": 142,
        "account_age_days": 0
    }
    """
    user_id = request.query_params.get('user_id')
    
    if not user_id:
        return Response(
            {'error': 'user_id parameter is required'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response(
            {'error': 'User not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    # Get or create user profile
    profile, created = UserProfile.objects.get_or_create(user=user)
    
    # Calculate account age in days
    account_age = timezone.now() - user.date_joined
    account_age_days = account_age.days
    
    # Prepare response
    response_data = {
        'sync_completed': profile.initial_sync_completed,
        'sync_timestamp': profile.initial_sync_timestamp.isoformat() if profile.initial_sync_timestamp else None,
        'transaction_count': profile.initial_sync_transaction_count,
        'account_age_days': account_age_days
    }
    
    serializer = InitialSyncStatusSerializer(data=response_data)
    if serializer.is_valid():
        return Response(serializer.data, status=status.HTTP_200_OK)
    else:
        return Response(response_data, status=status.HTTP_200_OK)


@api_view(['POST'])
def mark_initial_sync_complete_view(request):
    """
    Mark initial sync as complete for a user
    
    POST /api/sms/mark-initial-sync-complete/
    
    Request body:
    {
        "user_id": 123,
        "transaction_count": 142
    }
    
    Response:
    {
        "success": true,
        "message": "Initial sync marked as complete"
    }
    """
    # Validate request data
    serializer = MarkSyncCompleteRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {'error': 'Invalid request data', 'details': serializer.errors},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    validated_data = serializer.validated_data
    user_id = validated_data['user_id']
    transaction_count = validated_data['transaction_count']
    
    # Get user
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response(
            {'error': 'User not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    # Get or create user profile
    profile, created = UserProfile.objects.get_or_create(user=user)
    
    # Update initial sync fields
    profile.initial_sync_completed = True
    profile.initial_sync_timestamp = timezone.now()
    profile.initial_sync_transaction_count = transaction_count
    profile.save()
    
    # Prepare response
    response_data = {
        'success': True,
        'message': 'Initial sync marked as complete'
    }
    
    response_serializer = MarkSyncCompleteResponseSerializer(data=response_data)
    if response_serializer.is_valid():
        return Response(response_serializer.data, status=status.HTTP_200_OK)
    else:
        return Response(response_data, status=status.HTTP_200_OK)
