from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework import serializers
from account.models import Account, AccountType
from account.goal_models import Goal
from transaction.models import Transaction, Category, Tag, Budget, BudgetItem


class AccountTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AccountType
        fields = '__all__'


class AccountSerializer(serializers.ModelSerializer):
    type = AccountTypeSerializer(read_only=True)

    class Meta:
        model = Account
        fields = ['id', 'name', 'type', 'current_balance', 'is_active', 'description', 'created_at', 'updated_at']


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = '__all__'
        # `user` is assigned from the request in the view — never trusted from the client.
        read_only_fields = ('user',)


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = '__all__'


class TransactionSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True, allow_null=True)
    category_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), write_only=True, required=False
    )
    tag = TagSerializer(read_only=True, allow_null=True)
    account_name = serializers.CharField(source='account.name', read_only=True)
    merchant_name = serializers.SerializerMethodField()
    goal_id = serializers.PrimaryKeyRelatedField(
        queryset=Goal.objects.all(),
        source='goal',
        write_only=True,
        required=False,
        allow_null=True,
    )
    goal = serializers.PrimaryKeyRelatedField(read_only=True)  # expose the goal id for reads
    goal_name = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        read_only_fields = ['user_share_amount']
        fields = [
            'id', 'user', 'account', 'account_name', 'category', 'category_id', 'tag',
            'transaction_type', 'amount', 'description', 'merchant', 'merchant_name',
            'merchant_raw', 'date', 'is_recurring', 'is_auto', 'is_transfer', 'is_refund',
            'need_or_want', 'goal', 'goal_id', 'goal_name', 'splitwise_expense_id',
            'user_share_amount', 'created_at',
        ]

    def get_merchant_name(self, obj):
        """The clean, display-ready merchant name (never the PK or the description)."""
        if obj.merchant:
            return obj.merchant.display_name or obj.merchant.name
        return obj.merchant_raw or ''

    def get_goal_name(self, obj):
        if obj.goal_id is not None:
            return obj.goal.name
        return None

    def validate_amount(self, value):
        """
        Ensure amount is always stored as a positive Decimal.
        The sign of the transaction is determined by transaction_type (expense/income),
        not by the sign of the amount. Silently take abs() so clients sending negative
        values (e.g. -500 for an expense) don't receive a 400.
        """
        value = abs(value)
        return value.quantize(Decimal('0.01'))

    def create(self, validated_data):
        category_id = validated_data.pop('category_id', None)
        transaction = Transaction.objects.create(**validated_data)

        if category_id:
            try:
                category = Category.objects.get(id=category_id)
                transaction.category = category
                transaction.save()
            except Category.DoesNotExist:
                pass  # Category doesn't exist, leave as None

        return transaction

    def update(self, instance, validated_data):
        category_id = validated_data.pop('category_id', None)

        # Update other fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        # Handle category update
        if category_id is not None:
            if category_id:
                try:
                    category = Category.objects.get(id=category_id)
                    instance.category = category
                except Category.DoesNotExist:
                    pass  # Category doesn't exist, leave unchanged
            else:
                instance.category = None

        instance.save()
        return instance


class BudgetItemSerializer(serializers.ModelSerializer):
    """A planned line inside a budget. Derived fields (spent/remaining/%/status) are
    injected by the parent BudgetSerializer so they're computed once per budget."""
    category = CategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(),
        source='category',
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = BudgetItem
        fields = [
            'id', 'category', 'category_id', 'name', 'icon', 'planned_amount',
            'due_date', 'is_recurring', 'recurrence', 'is_fixed', 'notes', 'sort_order',
        ]
        read_only_fields = ['id']

    def validate_planned_amount(self, value):
        value = abs(value).quantize(Decimal('0.01'))
        if value <= 0:
            raise serializers.ValidationError("Planned amount must be greater than zero.")
        return value


class BudgetSerializer(serializers.ModelSerializer):
    """A budget PLAN with nested items. Spend/remaining/%/status/days are derived
    live in ``to_representation`` (see transaction.budget_utils)."""
    items = BudgetItemSerializer(many=True, required=False)
    category = CategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(),
        source='category',
        write_only=True,
        required=False,
        allow_null=True,
    )
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False,
        help_text="Optional — defaults to the sum of item planned amounts.",
    )

    class Meta:
        model = Budget
        fields = [
            'id', 'name', 'currency', 'category', 'category_id', 'amount', 'period',
            'start_date', 'end_date', 'is_active', 'is_recurring',
            'carry_over_enabled', 'carried_over_amount', 'items',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_amount(self, value):
        if value is None:
            return value
        return abs(value).quantize(Decimal('0.01'))

    def _sync_items(self, budget, items_data):
        for idx, item in enumerate(items_data):
            cat = item.get('category')
            BudgetItem.objects.create(
                budget=budget,
                category=cat,
                name=item.get('name') or (cat.name if cat else 'Item'),
                icon=item.get('icon', ''),
                planned_amount=item['planned_amount'],
                due_date=item.get('due_date'),
                is_recurring=item.get('is_recurring', False),
                recurrence=item.get('recurrence', 'none'),
                is_fixed=item.get('is_fixed', False),
                notes=item.get('notes', ''),
                sort_order=item.get('sort_order', idx),
            )

    def create(self, validated_data):
        from transaction.budget_utils import default_end_date
        items_data = validated_data.pop('items', [])
        validated_data['user'] = self.context['request'].user
        if not validated_data.get('end_date'):
            validated_data['end_date'] = default_end_date(
                validated_data.get('period', 'monthly'), validated_data['start_date']
            )
        if not validated_data.get('amount'):
            validated_data['amount'] = sum(
                (i['planned_amount'] for i in items_data), Decimal('0')
            ).quantize(Decimal('0.01'))
        budget = Budget.objects.create(**validated_data)
        self._sync_items(budget, items_data)
        budget.recompute_amount()
        return budget

    def update(self, instance, validated_data):
        items_data = validated_data.pop('items', None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            self._sync_items(instance, items_data)
            instance.recompute_amount()
        return instance

    def to_representation(self, instance):
        from transaction.budget_utils import compute_progress
        rep = super().to_representation(instance)
        progress = compute_progress(instance)
        for key in ('total_planned', 'total_spent', 'remaining', 'over_amount',
                    'available_amount'):
            rep[key] = str(progress[key])
        rep['percentage_used'] = progress['percentage_used']
        rep['status'] = progress['status']
        rep['status_label'] = progress['status_label']
        rep['days_left'] = progress['days_left']
        rep['days_total'] = progress['days_total']
        rep['days_until_start'] = progress['days_until_start']
        rep['is_future'] = progress['is_future']
        rep['is_completed'] = progress['is_completed']
        rep['time_label'] = progress['time_label']
        rep['by_category'] = [
            {**c, 'allocated': str(c['allocated']), 'spent': str(c['spent']),
             'remaining': str(c['remaining']), 'over_amount': str(c['over_amount'])}
            for c in progress['by_category'].values()
        ]
        # end_date is guaranteed resolved (defaulted) even if the column was null
        rep['start_date'] = progress['start_date']
        rep['end_date'] = progress['end_date']
        pmap = progress['items_by_id']
        for item_rep in rep.get('items', []):
            p = pmap.get(item_rep['id'])
            if not p:
                continue
            item_rep['spent'] = str(p['spent'])
            item_rep['remaining'] = str(p['remaining'])
            item_rep['over_amount'] = str(p['over_amount'])
            item_rep['percentage_used'] = p['percentage_used']
            item_rep['status'] = p['status']
            item_rep['status_label'] = p['status_label']
        return rep


class DashboardSerializer(serializers.Serializer):
    total_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_income = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_expense = serializers.DecimalField(max_digits=12, decimal_places=2)
    recent_transactions = TransactionSerializer(many=True)
    accounts = AccountSerializer(many=True)
