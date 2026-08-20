from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework import serializers
from account.models import Account, AccountType
from account.goal_models import Goal
from transaction.models import Transaction, Category, Tag, Budget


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
    goal_name = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = [
            'id', 'user', 'account', 'account_name', 'category', 'category_id', 'tag',
            'transaction_type', 'amount', 'description', 'merchant', 'merchant_name',
            'merchant_raw', 'date', 'is_recurring', 'is_auto', 'is_transfer', 'is_refund',
            'need_or_want', 'goal_id', 'goal_name', 'splitwise_expense_id', 'created_at',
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


class BudgetSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(),
        source='category',
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Budget
        fields = [
            'id', 'category', 'category_id', 'amount', 'period',
            'start_date', 'end_date', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_amount(self, value):
        value = abs(value)
        return value.quantize(Decimal('0.01'))

    def create(self, validated_data):
        validated_data['user'] = self.context['request'].user
        return super().create(validated_data)


class DashboardSerializer(serializers.Serializer):
    total_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_income = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_expense = serializers.DecimalField(max_digits=12, decimal_places=2)
    recent_transactions = TransactionSerializer(many=True)
    accounts = AccountSerializer(many=True)
