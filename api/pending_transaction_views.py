from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.db import transaction as db_transaction

from sms_parser.models import PendingTransaction
from transaction.models import Transaction, Merchant, Category
from account.models import Account
from api.pending_transaction_serializers import (
    PendingTransactionSerializer,
    PendingTransactionListSerializer,
    PendingTransactionEditSerializer,
    BulkApproveSerializer
)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_pending_transactions(request):
    """
    GET /api/sms/pending/
    List all pending transactions for the authenticated user.
    
    Query Parameters:
    - status: Filter by status (pending, approved, rejected, edited)
    - limit: Number of results to return (default: 50)
    - offset: Pagination offset (default: 0)
    """
    user = request.user
    
    # Get query parameters
    status_filter = request.GET.get('status', 'pending')
    limit = int(request.GET.get('limit', 50))
    offset = int(request.GET.get('offset', 0))
    
    # Query pending transactions
    queryset = PendingTransaction.objects.filter(
        user=user,
        status=status_filter
    ).select_related('merchant', 'category', 'sms_message')
    
    # Get total count
    total_count = queryset.count()
    
    # Apply pagination
    pending_txns = queryset[offset:offset + limit]
    
    # Serialize
    serializer = PendingTransactionListSerializer(pending_txns, many=True)
    
    return Response({
        'count': total_count,
        'results': serializer.data,
        'limit': limit,
        'offset': offset
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_pending_transaction(request, pk):
    """
    GET /api/sms/pending/<id>/
    Get detailed information about a specific pending transaction.
    """
    user = request.user
    
    pending_txn = get_object_or_404(
        PendingTransaction,
        pk=pk,
        user=user
    )
    
    serializer = PendingTransactionSerializer(pending_txn)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def approve_pending_transaction(request, pk):
    """
    POST /api/sms/pending/<id>/approve/
    Approve a pending transaction and create an actual transaction.
    
    This endpoint:
    1. Validates the pending transaction exists and belongs to the user
    2. Creates a Transaction from the pending transaction data
    3. Updates the pending transaction status to 'approved'
    4. Returns the created transaction
    """
    user = request.user
    
    # Get pending transaction
    pending_txn = get_object_or_404(
        PendingTransaction,
        pk=pk,
        user=user,
        status='pending'
    )
    
    try:
        with db_transaction.atomic():
            # Try to match the account from the original SMS using account discovery
            from account.account_discovery import AccountDiscovery
            discovery = AccountDiscovery(user=user)
            sms = pending_txn.sms_message
            account = discovery.assign_account_intelligently({
                'sender': sms.sender,
                'message': sms.message_body,
                'account_hint': discovery._extract_account_number(sms.message_body) or '',
            })

            # Fall back to first active account
            if not account:
                account = Account.objects.filter(user=user, is_active=True).first()

            if not account:
                return Response(
                    {'error': 'No active account found. Please create an account first.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Create transaction from pending transaction
            transaction_obj = Transaction.objects.create(
                user=user,
                account=account,
                category=pending_txn.category,
                merchant=pending_txn.merchant,
                merchant_raw=pending_txn.merchant_raw,
                transaction_type=pending_txn.transaction_type,
                amount=pending_txn.amount,
                description=pending_txn.description or f"Auto-created from SMS: {pending_txn.sms_message.sender}",
                date=pending_txn.date,
                is_auto=True,
                sms_hash=f"pending_{pending_txn.id}_{pending_txn.sms_message.id}"
            )
            
            # Update account balance
            from decimal import Decimal
            if pending_txn.transaction_type == 'expense':
                account.current_balance -= Decimal(str(pending_txn.amount))
            else:
                account.current_balance += Decimal(str(pending_txn.amount))
            account.save()

            # Update pending transaction status
            pending_txn.status = 'approved'
            pending_txn.reviewed_at = timezone.now()
            pending_txn.user_verified = True
            pending_txn.save()

            # Mark SMS as processed
            sms_message = pending_txn.sms_message
            sms_message.processed = True
            sms_message.transaction_created = True
            sms_message.save()
            
            return Response({
                'status': 'success',
                'message': 'Transaction approved and created',
                'transaction_id': transaction_obj.id,
                'pending_transaction_id': pending_txn.id
            }, status=status.HTTP_201_CREATED)
            
    except Exception as e:
        return Response(
            {'error': f'Failed to approve transaction: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reject_pending_transaction(request, pk):
    """
    POST /api/sms/pending/<id>/reject/
    Reject a pending transaction.
    
    This endpoint:
    1. Validates the pending transaction exists and belongs to the user
    2. Updates the status to 'rejected'
    3. Marks the SMS as processed (but no transaction created)
    """
    user = request.user
    
    # Get pending transaction
    pending_txn = get_object_or_404(
        PendingTransaction,
        pk=pk,
        user=user,
        status='pending'
    )
    
    try:
        with db_transaction.atomic():
            # Update pending transaction status
            pending_txn.status = 'rejected'
            pending_txn.reviewed_at = timezone.now()
            pending_txn.save()
            
            # Mark SMS as processed (but no transaction created)
            sms_message = pending_txn.sms_message
            sms_message.processed = True
            sms_message.transaction_created = False
            sms_message.save()
            
            return Response({
                'status': 'success',
                'message': 'Transaction rejected',
                'pending_transaction_id': pending_txn.id
            })
            
    except Exception as e:
        return Response(
            {'error': f'Failed to reject transaction: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def edit_pending_transaction(request, pk):
    """
    PUT /api/sms/pending/<id>/edit/
    Edit a pending transaction and then approve it.
    
    Request Body:
    {
        "amount": 500.00,
        "merchant_raw": "Swiggy",
        "merchant_id": 1,  // optional
        "category_id": 2,
        "transaction_type": "expense",
        "date": "2024-01-14T10:30:00Z",
        "description": "Food delivery"
    }
    
    This endpoint:
    1. Validates the pending transaction exists and belongs to the user
    2. Updates the pending transaction with edited data
    3. Records user corrections
    4. Creates a Transaction from the edited data
    5. Updates status to 'edited'
    """
    user = request.user
    
    # Get pending transaction
    pending_txn = get_object_or_404(
        PendingTransaction,
        pk=pk,
        user=user,
        status='pending'
    )
    
    # Validate and update pending transaction
    serializer = PendingTransactionEditSerializer(
        pending_txn,
        data=request.data,
        partial=True
    )
    
    if not serializer.is_valid():
        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )
    
    try:
        with db_transaction.atomic():
            # Update pending transaction
            updated_pending_txn = serializer.save()
            
            # Get user's default account
            account = Account.objects.filter(
                user=user,
                is_active=True
            ).first()
            
            if not account:
                return Response(
                    {'error': 'No active account found. Please create an account first.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Create transaction from edited pending transaction
            transaction_obj = Transaction.objects.create(
                user=user,
                account=account,
                category=updated_pending_txn.category,
                merchant=updated_pending_txn.merchant,
                merchant_raw=updated_pending_txn.merchant_raw,
                transaction_type=updated_pending_txn.transaction_type,
                amount=updated_pending_txn.amount,
                description=updated_pending_txn.description or f"Edited from SMS: {updated_pending_txn.sms_message.sender}",
                date=updated_pending_txn.date,
                is_auto=False,  # User edited, so not fully auto
                sms_hash=f"pending_{updated_pending_txn.id}_{updated_pending_txn.sms_message.id}"
            )
            
            # Update pending transaction status
            updated_pending_txn.status = 'edited'
            updated_pending_txn.reviewed_at = timezone.now()
            updated_pending_txn.user_verified = True
            updated_pending_txn.save()
            
            # Mark SMS as processed
            sms_message = updated_pending_txn.sms_message
            sms_message.processed = True
            sms_message.transaction_created = True
            sms_message.save()
            
            return Response({
                'status': 'success',
                'message': 'Transaction edited and approved',
                'transaction_id': transaction_obj.id,
                'pending_transaction_id': updated_pending_txn.id,
                'corrections': updated_pending_txn.user_corrections
            }, status=status.HTTP_201_CREATED)
            
    except Exception as e:
        return Response(
            {'error': f'Failed to edit and approve transaction: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def bulk_approve_pending_transactions(request):
    """
    POST /api/sms/pending/bulk-approve/
    Approve multiple pending transactions at once.
    
    Request Body:
    {
        "transaction_ids": [1, 2, 3, 4, 5]
    }
    
    This endpoint:
    1. Validates all transaction IDs exist and belong to the user
    2. Creates Transaction objects for each pending transaction
    3. Updates all pending transactions to 'approved' status
    4. Returns summary of results
    """
    user = request.user
    
    # Validate request data
    serializer = BulkApproveSerializer(
        data=request.data,
        context={'user': user}
    )
    
    if not serializer.is_valid():
        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )
    
    transaction_ids = serializer.validated_data['transaction_ids']
    
    try:
        with db_transaction.atomic():
            # Get user's default account
            account = Account.objects.filter(
                user=user,
                is_active=True
            ).first()
            
            if not account:
                return Response(
                    {'error': 'No active account found. Please create an account first.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get all pending transactions
            pending_txns = PendingTransaction.objects.filter(
                id__in=transaction_ids,
                user=user,
                status='pending'
            ).select_related('category', 'merchant', 'sms_message')
            
            created_transactions = []
            
            # Create transactions for each pending transaction
            for pending_txn in pending_txns:
                transaction_obj = Transaction.objects.create(
                    user=user,
                    account=account,
                    category=pending_txn.category,
                    merchant=pending_txn.merchant,
                    merchant_raw=pending_txn.merchant_raw,
                    transaction_type=pending_txn.transaction_type,
                    amount=pending_txn.amount,
                    description=pending_txn.description or f"Auto-created from SMS: {pending_txn.sms_message.sender}",
                    date=pending_txn.date,
                    is_auto=True,
                    sms_hash=f"pending_{pending_txn.id}_{pending_txn.sms_message.id}"
                )
                
                # Update pending transaction status
                pending_txn.status = 'approved'
                pending_txn.reviewed_at = timezone.now()
                pending_txn.user_verified = True
                pending_txn.save()
                
                # Mark SMS as processed
                sms_message = pending_txn.sms_message
                sms_message.processed = True
                sms_message.transaction_created = True
                sms_message.save()
                
                created_transactions.append({
                    'transaction_id': transaction_obj.id,
                    'pending_transaction_id': pending_txn.id,
                    'amount': float(transaction_obj.amount)
                })
            
            return Response({
                'status': 'success',
                'message': f'{len(created_transactions)} transactions approved',
                'transactions': created_transactions
            }, status=status.HTTP_201_CREATED)
            
    except Exception as e:
        return Response(
            {'error': f'Failed to bulk approve transactions: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_pending_count(request):
    """
    GET /api/sms/pending/count/
    Get count of pending transactions for the authenticated user.
    """
    user = request.user
    
    count = PendingTransaction.objects.filter(
        user=user,
        status='pending'
    ).count()
    
    return Response({
        'count': count
    })
