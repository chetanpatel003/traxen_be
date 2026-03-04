from rest_framework import viewsets, status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Sum
from datetime import datetime, timedelta
from decimal import Decimal

from account.models import Account, AccountType
from transaction.models import Transaction, Category, Tag, Merchant, MerchantCategoryMap
from account.account_discovery import AccountLearningSystem
from .serializers import (
    AccountSerializer, AccountTypeSerializer, TransactionSerializer,
    CategorySerializer, TagSerializer, DashboardSerializer
)


class AccountViewSet(viewsets.ModelViewSet):
    queryset = Account.objects.all()
    serializer_class = AccountSerializer
    
    def get_queryset(self):
        # Require authentication
        if self.request.user and self.request.user.is_authenticated:
            return Account.objects.filter(user=self.request.user, is_active=True)
        else:
            return Account.objects.none()


class AccountTypeViewSet(viewsets.ModelViewSet):
    queryset = AccountType.objects.all()
    serializer_class = AccountTypeSerializer


class TransactionViewSet(viewsets.ModelViewSet):
    queryset = Transaction.objects.all()
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]  # Require authentication
    
    def get_queryset(self):
        queryset = Transaction.objects.all().order_by('-date')
        
        # Use authenticated user from token
        if self.request.user and self.request.user.is_authenticated:
            queryset = queryset.filter(user=self.request.user)
        else:
            # No authentication - return empty queryset
            queryset = queryset.none()
        
        # Filter by account
        account_id = self.request.query_params.get('account_id', None)
        if account_id:
            queryset = queryset.filter(account_id=account_id)
        
        # Filter by category
        category_id = self.request.query_params.get('category_id', None)
        if category_id:
            queryset = queryset.filter(category_id=category_id)
        
        # Filter by transaction type
        transaction_type = self.request.query_params.get('type', None)
        if transaction_type:
            queryset = queryset.filter(transaction_type=transaction_type)
        
        # Filter by date range
        date_from = self.request.query_params.get('date_from', None)
        if date_from:
            queryset = queryset.filter(date__gte=date_from)
        
        date_to = self.request.query_params.get('date_to', None)
        if date_to:
            queryset = queryset.filter(date__lte=date_to)
        
        return queryset
    
    def _update_merchant_category_mapping(self, instance, old_category=None):
        """
        Update MerchantCategoryMap when user creates/updates a transaction.
        User's category selection takes precedence.
        """
        # Use merchant object or merchant_raw string
        merchant = instance.merchant or instance.merchant_raw
        if merchant and instance.category:
            # Only update if category changed or is new
            if old_category is None or (old_category and old_category.id != instance.category.id):
                MerchantCategoryMap.update_or_create_mapping(
                    merchant=merchant,
                    category=instance.category,
                    user=instance.user,
                    is_user_defined=True
                )
    
    def create(self, request, *args, **kwargs):
        """Override create to update MerchantCategoryMap and set user"""
        # Set user from authenticated request
        if request.user and request.user.is_authenticated:
            # Create mutable copy of request data
            data = request.data.copy()
            data['user'] = request.user.id
            request._full_data = data
        else:
            # No authentication - reject request
            return Response(
                {'error': 'Authentication required'},
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        response = super().create(request, *args, **kwargs)
        
        if response.status_code == status.HTTP_201_CREATED:
            # Get the created instance
            instance = Transaction.objects.get(pk=response.data['id'])
            self._update_merchant_category_mapping(instance)
        
        return response
    
    def update(self, request, *args, **kwargs):
        """Override update to record learning when account/category changes"""
        import logging
        logger = logging.getLogger(__name__)
        
        # Log the incoming request
        logger.info(f"🔍 UPDATE REQUEST - Transaction ID from URL: {kwargs.get('pk')}")
        logger.info(f"🔍 UPDATE REQUEST - Request user: {request.user}")
        logger.info(f"🔍 UPDATE REQUEST - Request data: {request.data}")
        
        try:
            instance = self.get_object()
            logger.info(f"🔍 FOUND TRANSACTION - ID: {instance.id}, User: {instance.user}, User ID: {instance.user_id}")
        except Exception as e:
            logger.error(f"🔍 ERROR GETTING TRANSACTION: {str(e)}")
            logger.error(f"🔍 Available transactions for user {request.user}: {list(Transaction.objects.filter(user=request.user).values_list('id', flat=True))}")
            raise
        
        # SECURITY: Verify the transaction belongs to the user making the request
        if request.user and request.user.is_authenticated:
            # Use authenticated user
            if instance.user != request.user:
                logger.error(f"🔍 PERMISSION DENIED - Transaction user: {instance.user} (ID: {instance.user_id}), Request user: {request.user} (ID: {request.user.id})")
                return Response(
                    {'error': 'You do not have permission to update this transaction'},
                    status=status.HTTP_403_FORBIDDEN
                )
        else:
            logger.error(f"🔍 NOT AUTHENTICATED - User: {request.user}")
            return Response(
                {'error': 'Authentication required'},
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        old_account = instance.account
        old_category = instance.category
        
        logger.info(f"🔍 PROCEEDING WITH UPDATE - Transaction ID: {instance.id}")
        
        # Perform update
        response = super().update(request, *args, **kwargs)
        
        logger.info(f"🔍 UPDATE SUCCESSFUL - Status: {response.status_code}")
        
        # Record learning if account changed
        instance.refresh_from_db()
        if old_account and instance.account and old_account.id != instance.account.id:
            AccountLearningSystem.record_user_correction(
                instance, old_account, instance.account
            )
        
        # Update MerchantCategoryMap if category changed
        self._update_merchant_category_mapping(instance, old_category)
        
        return response
    
    def partial_update(self, request, *args, **kwargs):
        """Override partial_update to record learning"""
        instance = self.get_object()
        
        # SECURITY: Verify the transaction belongs to the user making the request
        if request.user and request.user.is_authenticated:
            # Use authenticated user
            if instance.user != request.user:
                return Response(
                    {'error': 'You do not have permission to update this transaction'},
                    status=status.HTTP_403_FORBIDDEN
                )
        else:
            return Response(
                {'error': 'Authentication required'},
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        old_account = instance.account
        old_category = instance.category
        
        # Perform update
        response = super().partial_update(request, *args, **kwargs)
        
        # Record learning if account changed
        instance.refresh_from_db()
        if old_account and instance.account and old_account.id != instance.account.id:
            AccountLearningSystem.record_user_correction(
                instance, old_account, instance.account
            )
        
        # Update MerchantCategoryMap if category changed
        self._update_merchant_category_mapping(instance, old_category)
        
        return response
    
    def destroy(self, request, *args, **kwargs):
        """Override destroy to ensure user can only delete their own transactions"""
        instance = self.get_object()
        
        # SECURITY: Verify the transaction belongs to the user making the request
        if request.user and request.user.is_authenticated:
            # Use authenticated user
            if instance.user != request.user:
                return Response(
                    {'error': 'You do not have permission to delete this transaction'},
                    status=status.HTTP_403_FORBIDDEN
                )
        else:
            return Response(
                {'error': 'Authentication required'},
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        return super().destroy(request, *args, **kwargs)


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    pagination_class = None  # Disable pagination for categories


class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    pagination_class = None  # Disable pagination for tags


@api_view(['GET'])
def dashboard_view(request):
    """
    Get dashboard data including balance, income, expense, and recent transactions
    """
    # Require authentication
    if not request.user or not request.user.is_authenticated:
        return Response(
            {'error': 'Authentication required'},
            status=status.HTTP_401_UNAUTHORIZED
        )
    
    user = request.user
    
    # Get all accounts for user
    accounts = Account.objects.filter(user=user, is_active=True)
    
    # Calculate total balance
    total_balance = accounts.aggregate(
        total=Sum('current_balance')
    )['total'] or Decimal('0.00')
    
    # Get current month's start date
    today = datetime.now()
    month_start = datetime(today.year, today.month, 1)
    
    # Get monthly income
    monthly_income = Transaction.objects.filter(
        user=user,
        transaction_type='income',
        date__gte=month_start
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    
    # Get monthly expense
    monthly_expense = Transaction.objects.filter(
        user=user,
        transaction_type='expense',
        date__gte=month_start
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    
    # Get recent transactions (last 10)
    recent_transactions = Transaction.objects.filter(
        user=user
    ).order_by('-date')[:10]
    
    data = {
        'total_balance': total_balance,
        'monthly_income': monthly_income,
        'monthly_expense': monthly_expense,
        'recent_transactions': recent_transactions,
        'accounts': accounts
    }
    
    serializer = DashboardSerializer(data)
    return Response(serializer.data)
