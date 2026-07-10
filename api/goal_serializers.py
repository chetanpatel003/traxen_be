from rest_framework import serializers
from account.goal_models import Goal, GoalContribution
from django.utils import timezone
from dateutil.relativedelta import relativedelta


class GoalContributionSerializer(serializers.ModelSerializer):
    transaction_id = serializers.PrimaryKeyRelatedField(
        source='transaction', read_only=True
    )

    class Meta:
        model = GoalContribution
        fields = [
            'id', 'amount', 'note', 'contribution_date', 'created_at', 'transaction_id'
        ]
        read_only_fields = ['id', 'created_at', 'transaction_id']


class LinkedTransactionSerializer(serializers.Serializer):
    """Minimal read-only representation of a transaction linked to a goal."""
    id = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    description = serializers.CharField()
    date = serializers.DateTimeField()
    transaction_type = serializers.CharField()


class GoalSerializer(serializers.ModelSerializer):
    progress_percentage = serializers.ReadOnlyField()
    remaining_amount = serializers.ReadOnlyField()
    is_on_track = serializers.ReadOnlyField()
    contributions = GoalContributionSerializer(many=True, read_only=True)
    linked_transactions = serializers.SerializerMethodField()

    class Meta:
        model = Goal
        fields = [
            'id', 'name', 'icon', 'target_amount', 'current_amount',
            'timeline_months', 'status', 'start_date', 'target_date',
            'completed_date', 'progress_percentage', 'remaining_amount',
            'is_on_track', 'contributions', 'linked_transactions',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'current_amount', 'target_date', 'completed_date',
            'created_at', 'updated_at'
        ]

    def get_linked_transactions(self, obj):
        txns = obj.transactions.all()
        return LinkedTransactionSerializer(txns, many=True).data
    
    def validate_target_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Target amount must be greater than 0")
        return value
    
    def validate_timeline_months(self, value):
        if value < 1:
            raise serializers.ValidationError("Timeline must be at least 1 month")
        if value > 600:  # 50 years max
            raise serializers.ValidationError("Timeline cannot exceed 600 months")
        return value


class GoalCreateSerializer(serializers.ModelSerializer):
    """Simplified serializer for goal creation"""
    
    class Meta:
        model = Goal
        fields = ['name', 'icon', 'target_amount', 'timeline_months']
    
    def validate_target_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Target amount must be greater than 0")
        return value
    
    def validate_timeline_months(self, value):
        if value < 1:
            raise serializers.ValidationError("Timeline must be at least 1 month")
        if value > 600:
            raise serializers.ValidationError("Timeline cannot exceed 600 months")
        return value
    
    def create(self, validated_data):
        # Add user from context
        user = self.context['request'].user
        validated_data['user'] = user
        
        # Calculate target date
        start_date = timezone.now()
        target_date = start_date + relativedelta(months=validated_data['timeline_months'])
        validated_data['start_date'] = start_date
        validated_data['target_date'] = target_date
        
        return super().create(validated_data)


class GoalUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating goals"""
    
    class Meta:
        model = Goal
        fields = ['name', 'icon', 'target_amount', 'timeline_months', 'status']
    
    def validate_status(self, value):
        # Don't allow changing from completed to active
        if self.instance and self.instance.status == 'completed' and value == 'active':
            raise serializers.ValidationError("Cannot reactivate a completed goal")
        return value
    
    def update(self, instance, validated_data):
        # Recalculate target date if timeline changed
        if 'timeline_months' in validated_data:
            instance.target_date = instance.start_date + relativedelta(
                months=validated_data['timeline_months']
            )
        
        return super().update(instance, validated_data)


class AddContributionSerializer(serializers.Serializer):
    """Serializer for adding contributions to a goal"""
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0.01)
    note = serializers.CharField(required=False, allow_blank=True, max_length=500)
    
    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Contribution amount must be greater than 0")
        return value
    
    def create(self, validated_data):
        goal = self.context['goal']
        contribution = GoalContribution.objects.create(
            goal=goal,
            **validated_data
        )
        return contribution
