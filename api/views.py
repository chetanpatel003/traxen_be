from rest_framework import viewsets, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum, Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from account.models import Account, AccountType
from account.goal_models import Goal, GoalContribution
from transaction.models import Transaction, Category, Tag, Merchant, MerchantCategoryMap, Budget, BudgetItem
from account.account_discovery import AccountLearningSystem
from .serializers import (
    AccountSerializer, AccountTypeSerializer, TransactionSerializer,
    CategorySerializer, TagSerializer, DashboardSerializer, BudgetSerializer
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


class BudgetViewSet(viewsets.ModelViewSet):
    """
    CRUD for user spending budgets (used by the analytics health score).

    list/create   -> GET/POST   /api/budgets/
    retrieve/...  -> GET/PUT/PATCH/DELETE /api/budgets/<pk>/
    """
    queryset = Budget.objects.all()
    serializer_class = BudgetSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if not (user and user.is_authenticated):
            return Budget.objects.none()
        qs = (
            Budget.objects.filter(user=user)
            .select_related('category')
            .prefetch_related('items__category')
        )
        status_param = (self.request.query_params.get('status') or '').lower()
        today = timezone.now().date()
        if status_param == 'active':
            qs = qs.filter(is_active=True).filter(
                Q(end_date__gte=today) | Q(end_date__isnull=True)
            )
        elif status_param == 'completed':
            qs = qs.filter(Q(is_active=False) | Q(end_date__lt=today))
        return qs

    @action(detail=True, methods=['post'])
    def add_expense(self, request, pk=None):
        """
        Log a real expense against this budget (spec §20). Creates a normal
        expense ``Transaction`` (so it flows into analytics/history) tagged to the
        matching budget item, then returns the refreshed budget with derived totals.

        Body: { category_id, amount, date?, notes?, budget_item_id? }
        No account is attached (manual budget entry), so no balance mutation.
        """
        budget = self.get_object()

        # amount
        try:
            amount = Decimal(str(request.data.get('amount'))).quantize(Decimal('0.01'))
        except (InvalidOperation, TypeError):
            return Response({'error': 'A valid amount is required.', 'code': 'INVALID_AMOUNT'},
                            status=status.HTTP_400_BAD_REQUEST)
        if amount <= 0:
            return Response({'error': 'Amount must be greater than zero.', 'code': 'INVALID_AMOUNT'},
                            status=status.HTTP_400_BAD_REQUEST)

        # category (required) — must be usable by this user
        category = None
        cat_id = request.data.get('category_id')
        if cat_id is not None:
            category = Category.objects.filter(
                Q(id=cat_id) & (Q(user=request.user) | Q(user__isnull=True))
            ).first()
        if category is None:
            return Response({'error': 'A valid category_id is required.', 'code': 'INVALID_CATEGORY'},
                            status=status.HTTP_400_BAD_REQUEST)

        # explicit item link, else resolve by category within this budget (audit trail)
        budget_item = None
        item_id = request.data.get('budget_item_id')
        if item_id is not None:
            budget_item = budget.items.filter(id=item_id).first()
        if budget_item is None:
            budget_item = budget.items.filter(category=category).first()

        # date -> aware datetime (default: now)
        when = timezone.now()
        raw_date = request.data.get('date')
        if raw_date:
            parsed = None
            for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
                try:
                    parsed = datetime.strptime(str(raw_date)[:len(fmt) if 'T' not in fmt else 19], fmt)
                    break
                except ValueError:
                    continue
            if parsed is not None:
                when = timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed

        txn = Transaction.objects.create(
            user=request.user,
            account=None,
            category=category,
            transaction_type='expense',
            amount=amount,
            description=request.data.get('notes', '') or '',
            date=when,
            budget_item=budget_item,
            need_or_want='need' if (budget_item and budget_item.is_fixed) else 'want',
            is_auto=False,
        )

        data = BudgetSerializer(budget, context={'request': request}).data
        return Response({'transaction_id': txn.id, 'budget': data}, status=status.HTTP_201_CREATED)


class TransactionPagination(PageNumberPagination):
    """Default 100/page, but the client can request more via ?page_size= (up to 2000)."""
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 2000


class TransactionViewSet(viewsets.ModelViewSet):
    queryset = Transaction.objects.all()
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]  # Require authentication
    pagination_class = TransactionPagination

    def get_queryset(self):
        # select_related is what makes this endpoint fast, not the indexes — the row query
        # is an index scan taking well under a millisecond, while serializing 100 rows
        # without this fired 289 queries. Every FK named here is one the serializer
        # dereferences per row: category and merchant directly, account via account_name,
        # goal via goal_name. (`tag` is declared on the serializer but is not a field on
        # the model, so there is nothing to join.)
        queryset = (Transaction.objects
                    .select_related('category', 'merchant', 'account', 'goal')
                    .order_by('-date', '-created_at'))
        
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

        # Free-text search across the fields the user actually sees on a transaction row:
        # the title/description, the payee, and the category name.
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(description__icontains=search)
                | Q(merchant_raw__icontains=search)
                | Q(merchant__name__icontains=search)
                | Q(category__name__icontains=search)
            )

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

    def _validate_goal_ownership(self, goal, user):
        """
        Raise PermissionError if goal does not belong to user or is not active.
        Returns True if validation passes.
        """
        if goal is None:
            return True
        if goal.user_id != user.id:
            raise PermissionError("Goal does not belong to this user.")
        if goal.status not in ('active', 'paused'):
            raise ValueError("Goal is not active.")
        return True

    def _sync_goal_contribution(self, instance, old_goal=None):
        """
        Keep GoalContribution in sync with the transaction's goal field.

        Rules:
        - If the goal has not changed, do nothing.
        - If the goal was removed (new goal is None), delete any existing contribution
          for this transaction and adjust the old goal's current_amount downward.
        - If the goal changed (or was newly set), delete any existing contribution for
          this transaction on the old goal (adjusting its balance), then create a new
          GoalContribution on the new goal (GoalContribution.save() will increment
          the goal's current_amount automatically).
        """
        new_goal = instance.goal

        old_goal_id = old_goal.id if old_goal else None
        new_goal_id = new_goal.id if new_goal else None

        if old_goal_id == new_goal_id:
            # The goal link itself did not change. But the transaction's amount
            # may have been edited — if so the existing contribution and the
            # goal's running total are now stale and must be reconciled, or the
            # goal's remaining amount would never move on an amount edit.
            if new_goal_id is None:
                return  # Not linked to any goal — nothing to reconcile.

            contribution = GoalContribution.objects.filter(
                transaction=instance, goal_id=new_goal_id
            ).first()
            if contribution is None:
                # Linked to a goal but missing its contribution row (e.g. legacy
                # data). Create it so the goal reflects this transaction.
                GoalContribution.objects.create(
                    goal=new_goal,
                    transaction=instance,
                    amount=instance.amount,
                    note=f"Linked from transaction #{instance.id}",
                )
                return

            if contribution.amount != instance.amount:
                delta = instance.amount - contribution.amount
                new_goal.refresh_from_db()
                new_goal.current_amount = max(
                    Decimal('0.00'),
                    new_goal.current_amount + delta,
                )
                new_goal.save(update_fields=['current_amount', 'updated_at'])
                contribution.amount = instance.amount
                contribution.save(update_fields=['amount'])
            return

        # Remove contribution tied to this transaction on the old goal
        if old_goal_id is not None:
            old_contribution = GoalContribution.objects.filter(
                transaction=instance, goal_id=old_goal_id
            ).first()
            if old_contribution:
                # Reverse the amount from the goal before deleting
                old_goal.refresh_from_db()
                old_goal.current_amount = max(
                    Decimal('0.00'),
                    old_goal.current_amount - old_contribution.amount,
                )
                old_goal.save(update_fields=['current_amount', 'updated_at'])
                old_contribution.delete()

        # Create a new contribution on the new goal
        if new_goal_id is not None:
            GoalContribution.objects.create(
                goal=new_goal,
                transaction=instance,
                amount=instance.amount,
                note=f"Linked from transaction #{instance.id}",
            )

    def _normalize_goal_alias(self, request):
        """Back-compat: older/deployed mobile builds send ``goal`` while the API
        field is ``goal_id``. Translate ``goal`` -> ``goal_id`` in the request
        data so the existing goal_id path (serializer + ownership validation)
        handles it. Idempotent and a no-op when ``goal`` is absent."""
        data = request.data
        if 'goal' in data and 'goal_id' not in data:
            try:
                data['goal_id'] = data['goal']
                del data['goal']
            except (TypeError, AttributeError):
                # Immutable (e.g. QueryDict) — copy, mutate, and re-attach.
                mutable = data.copy()
                mutable['goal_id'] = mutable['goal']
                del mutable['goal']
                request._full_data = mutable

    def create(self, request, *args, **kwargs):
        # Back-compat: accept legacy ``goal`` field from deployed app builds.
        self._normalize_goal_alias(request)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        # Validate goal ownership before saving
        goal = serializer.validated_data.get('goal')
        if goal is not None:
            self._validate_goal_ownership(goal, self.request.user)

        instance = serializer.save(user=self.request.user)
        self._update_merchant_category_mapping(instance)

        # Create GoalContribution if a goal was linked
        if instance.goal_id is not None:
            GoalContribution.objects.create(
                goal=instance.goal,
                transaction=instance,
                amount=instance.amount,
                note=f"Linked from transaction #{instance.id}",
            )
    
    def update(self, request, *args, **kwargs):
        """Override update to record learning when account/category changes"""
        # Back-compat: older mobile builds send 'goal'; the API field is 'goal_id'.
        self._normalize_goal_alias(request)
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
        old_description = instance.description
        old_goal = instance.goal

        logger.info(f"🔍 PROCEEDING WITH UPDATE - Transaction ID: {instance.id}")

        # Validate goal ownership if goal is being changed
        incoming_goal_id = request.data.get('goal_id')
        if incoming_goal_id is not None:
            try:
                new_goal = Goal.objects.get(pk=incoming_goal_id)
                self._validate_goal_ownership(new_goal, request.user)
            except Goal.DoesNotExist:
                return Response(
                    {'error': 'Goal not found.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except (PermissionError, ValueError) as exc:
                return Response(
                    {'error': str(exc)},
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Force partial=True so that PUT requests do not require all fields.
        # This makes PUT behave like PATCH — only the supplied fields are updated.
        kwargs['partial'] = True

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

        # Auto-categorize from a user-typed description (the "quick edit from
        # notification" flow sends description + need_or_want but no category).
        self._auto_categorize_from_description(instance, request, old_category, old_description)

        # Sync GoalContribution if goal changed
        self._sync_goal_contribution(instance, old_goal=old_goal)

        # A contribution can push a goal past a milestone. The sender walks every goal and
        # dedups per milestone, so calling it broadly is idempotent — cheaper than trying
        # to detect which of this method's several exit paths moved an amount.
        try:
            from notifications.services import notify_goal_update
            if old_goal or instance.goal_id:
                notify_goal_update(request.user)
        except Exception:
            pass

        # Re-serialize: DRF built the response BEFORE the post-processing above ran, so a
        # category derived from the description was saved but not returned. The app renders
        # the row straight from this payload, which made a correct save look like it had
        # done nothing until the next refresh.
        instance.refresh_from_db()
        response.data = self.get_serializer(instance).data

        return response

    def _auto_categorize_from_description(self, instance, request, old_category=None,
                                          old_description=None):
        """When the request provides a ``description``, derive the category from the
        description (+ merchant) text. Respects a deliberate category choice in the same
        request; never fails the update.

        A category in the payload is NOT proof the user chose one. The transaction editor
        pre-fills the picker with the current category and posts it back on every save, so
        treating "category present" as "user decided" silently disabled this for every
        in-app edit — a transaction described as "Electricity bill home" stayed General
        Expense. Only a category that DIFFERS from the one the row had BEFORE this request
        is a real choice; comparing against the saved row can't work, because by the time
        this runs the update has already been applied.
        """
        data = request.data
        if 'description' not in data:
            return

        sent_category = data.get('category_id', data.get('category'))
        old_id = old_category.id if old_category else None
        if sent_category not in (None, ''):
            sent_id = getattr(sent_category, 'id', sent_category)
            if str(sent_id) != str(old_id or ''):
                return  # user picked a different category — that wins

        # The editor also posts `description` back unchanged when the user is only editing
        # the amount or the date. Re-deriving then would quietly undo a correction they
        # made earlier, so only act when there is something new to act on: either the
        # description actually changed, or the category is still the "we couldn't tell"
        # default and can only improve.
        from sms_parser.transaction_creator import is_placeholder_category
        description_changed = (data.get('description') or '') != (old_description or '')
        if not description_changed and old_category and not is_placeholder_category(old_category):
            return
        try:
            from sms_parser.transaction_creator import categorize_from_text, default_category
            is_expense = (instance.transaction_type == 'expense')
            merchant_text = ' '.join(p for p in [
                instance.merchant_raw or '',
                instance.merchant.display_name if instance.merchant else '',
            ] if p)

            if description_changed:
                # The user has just told us what this is, so their words decide — the
                # merchant must not override them (re-describing a Swiggy charge as
                # "football" should not stay Food & Dining because of the payee).
                cat = categorize_from_text(instance.description or '', is_expense=is_expense)
                # Nothing matched: the previous category described the OLD description and
                # is now stale, so fall back to the default rather than leave it wrong.
                if cat is None:
                    cat = default_category(instance.transaction_type)
            else:
                # Only improving a placeholder on an unrelated edit — the merchant is fair
                # game here, and a non-match leaves the row untouched.
                cat = categorize_from_text(
                    ' '.join(p for p in [instance.description or '', merchant_text] if p),
                    is_expense=is_expense,
                )
            if cat and cat.id != instance.category_id:
                instance.category = cat
                instance.save(update_fields=['category', 'updated_at'])
        except Exception:
            pass  # categorization is best-effort — never break the update

    def partial_update(self, request, *args, **kwargs):
        """Override partial_update to record learning"""
        # Back-compat: older mobile builds send 'goal'; the API field is 'goal_id'.
        self._normalize_goal_alias(request)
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
        
        # Validate goal ownership if goal is being changed
        incoming_goal_id = request.data.get('goal_id')
        if incoming_goal_id is not None:
            try:
                new_goal = Goal.objects.get(pk=incoming_goal_id)
                self._validate_goal_ownership(new_goal, request.user)
            except Goal.DoesNotExist:
                return Response(
                    {'error': 'Goal not found.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except (PermissionError, ValueError) as exc:
                return Response(
                    {'error': str(exc)},
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Perform update.
        # NOTE: DRF's partial_update delegates to self.update(), which is
        # overridden above and already performs the account-learning, merchant-map
        # update, and GoalContribution sync. Do NOT repeat them here — otherwise a
        # PATCH runs the goal sync twice and double-counts Goal.current_amount.
        return super().partial_update(request, *args, **kwargs)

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

        # Clean up GoalContribution before deleting the transaction
        if instance.goal_id is not None:
            contribution = GoalContribution.objects.filter(transaction=instance).first()
            if contribution:
                goal = instance.goal
                goal.refresh_from_db()
                goal.current_amount = max(
                    Decimal('0.00'),
                    goal.current_amount - contribution.amount,
                )
                goal.save(update_fields=['current_amount', 'updated_at'])
                contribution.delete()

        return super().destroy(request, *args, **kwargs)


class CategoryViewSet(viewsets.ModelViewSet):
    # `queryset` is only used by the router to derive the basename; the real,
    # user-scoped list comes from get_queryset() below.
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None  # Disable pagination for categories

    def get_queryset(self):
        # Every user sees the global/system categories (user IS NULL) plus their
        # own private categories — never anyone else's.
        return Category.objects.filter(
            Q(user__isnull=True) | Q(user=self.request.user)
        ).order_by('id')

    def create(self, request, *args, **kwargs):
        """
        Create a category, or hand back the one that already covers this name.

        Without this, typing a name that already exists — most often a GLOBAL name like
        'Rent' — minted a private duplicate. The two then split the user's data silently:
        transactions auto-categorised to the global 'Rent' while a budget line pointed at
        the private one, so the budget showed no spend against a category that plainly had
        some. Reusing the visible match keeps one name meaning one thing.
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = (serializer.validated_data.get('name') or '').strip()

        existing = self.get_queryset().filter(name__iexact=name).first() if name else None
        if existing:
            # 200, not 201: nothing was created. The client wants the id for this name,
            # and by returning the existing one it lands on the same category the parser
            # and every other screen already use.
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)

        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        # A category a user creates belongs to that user only.
        serializer.save(user=self.request.user)

    def _assert_owned(self, instance):
        # Users may only edit/delete their OWN categories — global categories and
        # other users' categories are read-only to them.
        if instance.user_id != self.request.user.id:
            raise PermissionDenied('You can only modify categories you created.')

    def perform_update(self, serializer):
        self._assert_owned(serializer.instance)
        serializer.save(user=self.request.user)

    def perform_destroy(self, instance):
        self._assert_owned(instance)
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError(
                'This category is still used by one or more transactions and cannot be deleted.'
            )


class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    pagination_class = None  # Disable pagination for tags


@api_view(['GET', 'POST', 'PATCH'])
@permission_classes([IsAuthenticated])
def emergency_fund_view(request):
    """
    Get or set the authenticated user's emergency-fund target/current amounts.
    These feed the Emergency Fund component of the analytics health score.

    GET   -> current values
    POST/PATCH body: {"emergency_fund_target": "150000.00", "emergency_fund_current": "95000.00"}
    """
    profile = getattr(request.user, 'profile', None)
    if profile is None:
        return Response({'error': 'Profile not found', 'code': 'NO_PROFILE'},
                        status=status.HTTP_404_NOT_FOUND)

    if request.method in ('POST', 'PATCH'):
        try:
            if 'emergency_fund_target' in request.data:
                target = request.data.get('emergency_fund_target')
                profile.emergency_fund_target = (
                    None if target in (None, '') else Decimal(str(target)).quantize(Decimal('0.01'))
                )
            if 'emergency_fund_current' in request.data:
                current = request.data.get('emergency_fund_current')
                profile.emergency_fund_current = Decimal(str(current or 0)).quantize(Decimal('0.01'))
        except (InvalidOperation, ValueError):
            return Response({'error': 'Amounts must be valid numbers', 'code': 'INVALID_AMOUNT'},
                            status=status.HTTP_400_BAD_REQUEST)
        profile.save(update_fields=['emergency_fund_target', 'emergency_fund_current', 'updated_at'])

    return Response({
        'emergency_fund_target': (
            str(profile.emergency_fund_target) if profile.emergency_fund_target is not None else None
        ),
        'emergency_fund_current': str(profile.emergency_fund_current),
    })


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
    
    # Get current month's start date (timezone-aware; USE_TZ is enabled)
    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    
    # Get monthly income
    # is_transfer excluded throughout: money moved between the user's own accounts is
    # neither income nor spending, and counting it as either double-counts the same rupee.
    monthly_income = Transaction.objects.filter(
        user=user,
        transaction_type='income',
        is_transfer=False,
        date__gte=month_start
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    
    # Get monthly expense
    monthly_expense = Transaction.objects.filter(
        user=user,
        transaction_type='expense',
        is_transfer=False,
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
