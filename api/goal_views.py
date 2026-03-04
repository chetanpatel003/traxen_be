from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from account.goal_models import Goal, GoalContribution
from .goal_serializers import (
    GoalSerializer, GoalCreateSerializer, GoalUpdateSerializer,
    AddContributionSerializer, GoalContributionSerializer
)
import logging

logger = logging.getLogger(__name__)


class GoalViewSet(viewsets.ModelViewSet):
    """
    ViewSet for Goal CRUD operations
    
    list: GET /api/goals/ - List all user's goals
    create: POST /api/goals/ - Create a new goal
    retrieve: GET /api/goals/{id}/ - Get goal details
    update: PUT /api/goals/{id}/ - Update goal
    partial_update: PATCH /api/goals/{id}/ - Partial update
    destroy: DELETE /api/goals/{id}/ - Delete goal
    
    Custom actions:
    - add_contribution: POST /api/goals/{id}/add_contribution/
    - complete: POST /api/goals/{id}/complete/
    - pause: POST /api/goals/{id}/pause/
    - resume: POST /api/goals/{id}/resume/
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        """Filter goals by authenticated user"""
        return Goal.objects.filter(user=self.request.user).prefetch_related('contributions')
    
    def get_serializer_class(self):
        """Return appropriate serializer based on action"""
        if self.action == 'create':
            return GoalCreateSerializer
        elif self.action in ['update', 'partial_update']:
            return GoalUpdateSerializer
        return GoalSerializer
    
    def create(self, request, *args, **kwargs):
        """Create a new goal"""
        serializer = self.get_serializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        goal = serializer.save()
        
        # Return full goal data
        response_serializer = GoalSerializer(goal)
        logger.info(f"Goal created: {goal.id} for user {request.user.id}")
        
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)
    
    def update(self, request, *args, **kwargs):
        """Update a goal"""
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        goal = serializer.save()
        
        # Return full goal data
        response_serializer = GoalSerializer(goal)
        logger.info(f"Goal updated: {goal.id}")
        
        return Response(response_serializer.data)
    
    def destroy(self, request, *args, **kwargs):
        """Delete a goal"""
        instance = self.get_object()
        goal_id = instance.id
        instance.delete()
        logger.info(f"Goal deleted: {goal_id}")
        
        return Response(
            {'message': 'Goal deleted successfully'},
            status=status.HTTP_204_NO_CONTENT
        )
    
    @action(detail=True, methods=['post'])
    def add_contribution(self, request, pk=None):
        """
        Add a contribution to a goal
        POST /api/goals/{id}/add_contribution/
        {
            "amount": 5000,
            "note": "Monthly savings"
        }
        """
        goal = self.get_object()
        
        if goal.status not in ['active', 'paused']:
            return Response(
                {'error': 'Cannot add contribution to completed or cancelled goal'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        serializer = AddContributionSerializer(
            data=request.data,
            context={'goal': goal}
        )
        serializer.is_valid(raise_exception=True)
        contribution = serializer.save()
        
        # Return updated goal data
        goal.refresh_from_db()
        goal_serializer = GoalSerializer(goal)
        
        logger.info(f"Contribution added to goal {goal.id}: ₹{contribution.amount}")
        
        return Response({
            'message': 'Contribution added successfully',
            'contribution': GoalContributionSerializer(contribution).data,
            'goal': goal_serializer.data
        }, status=status.HTTP_201_CREATED)
    
    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        """
        Mark a goal as completed
        POST /api/goals/{id}/complete/
        """
        goal = self.get_object()
        
        if goal.status == 'completed':
            return Response(
                {'message': 'Goal is already completed'},
                status=status.HTTP_200_OK
            )
        
        goal.status = 'completed'
        from django.utils import timezone
        goal.completed_date = timezone.now()
        goal.save()
        
        logger.info(f"Goal completed: {goal.id}")
        
        return Response({
            'message': 'Goal marked as completed',
            'goal': GoalSerializer(goal).data
        })
    
    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """
        Pause a goal
        POST /api/goals/{id}/pause/
        """
        goal = self.get_object()
        
        if goal.status != 'active':
            return Response(
                {'error': 'Only active goals can be paused'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        goal.status = 'paused'
        goal.save()
        
        logger.info(f"Goal paused: {goal.id}")
        
        return Response({
            'message': 'Goal paused',
            'goal': GoalSerializer(goal).data
        })
    
    @action(detail=True, methods=['post'])
    def resume(self, request, pk=None):
        """
        Resume a paused goal
        POST /api/goals/{id}/resume/
        """
        goal = self.get_object()
        
        if goal.status != 'paused':
            return Response(
                {'error': 'Only paused goals can be resumed'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        goal.status = 'active'
        goal.save()
        
        logger.info(f"Goal resumed: {goal.id}")
        
        return Response({
            'message': 'Goal resumed',
            'goal': GoalSerializer(goal).data
        })
    
    @action(detail=False, methods=['get'])
    def stats(self, request):
        """
        Get goal statistics for the user
        GET /api/goals/stats/
        """
        goals = self.get_queryset()
        
        total_goals = goals.count()
        active_goals = goals.filter(status='active').count()
        completed_goals = goals.filter(status='completed').count()
        
        total_target = sum(float(g.target_amount) for g in goals)
        total_saved = sum(float(g.current_amount) for g in goals)
        
        on_track_count = sum(1 for g in goals.filter(status='active') if g.is_on_track)
        
        return Response({
            'total_goals': total_goals,
            'active_goals': active_goals,
            'completed_goals': completed_goals,
            'total_target_amount': total_target,
            'total_saved_amount': total_saved,
            'on_track_goals': on_track_count,
            'overall_progress': (total_saved / total_target * 100) if total_target > 0 else 0
        })


# Alternative function-based views (if you prefer)
@api_view(['GET', 'POST'])
def goal_list_create(request):
    """
    GET /api/goals/ - List all goals
    POST /api/goals/ - Create a new goal
    """
    if request.method == 'GET':
        goals = Goal.objects.filter(user=request.user)
        serializer = GoalSerializer(goals, many=True)
        return Response(serializer.data)
    
    elif request.method == 'POST':
        serializer = GoalCreateSerializer(data=request.data, context={'request': request})
        if serializer.is_valid():
            goal = serializer.save()
            response_serializer = GoalSerializer(goal)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
def goal_detail(request, pk):
    """
    GET /api/goals/{id}/ - Get goal details
    PUT /api/goals/{id}/ - Update goal
    PATCH /api/goals/{id}/ - Partial update
    DELETE /api/goals/{id}/ - Delete goal
    """
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    
    if request.method == 'GET':
        serializer = GoalSerializer(goal)
        return Response(serializer.data)
    
    elif request.method in ['PUT', 'PATCH']:
        partial = request.method == 'PATCH'
        serializer = GoalUpdateSerializer(goal, data=request.data, partial=partial)
        if serializer.is_valid():
            updated_goal = serializer.save()
            response_serializer = GoalSerializer(updated_goal)
            return Response(response_serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    elif request.method == 'DELETE':
        goal.delete()
        return Response({'message': 'Goal deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
