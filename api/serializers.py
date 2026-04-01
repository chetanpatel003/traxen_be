from django.contrib.auth.models import User
from rest_framework import serializers
from account.models import Account, AccountType
from transaction.models import Transaction, Category, Tag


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

    class Meta:
        model = Transaction
        fields = ['id', 'user', 'account', 'account_name', 'category', 'category_id', 'tag', 'transaction_type',
                  'amount', 'description', 'merchant', 'date', 'is_recurring', 'is_auto', 'need_or_want', 'created_at']
    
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


class DashboardSerializer(serializers.Serializer):
    total_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_income = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_expense = serializers.DecimalField(max_digits=12, decimal_places=2)
    recent_transactions = TransactionSerializer(many=True)
    accounts = AccountSerializer(many=True)
