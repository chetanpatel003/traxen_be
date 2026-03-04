"""
API Views for Merchant Learning System
"""

import logging
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from transaction.models import Merchant, Category, UserMerchantMapping
from sms_parser.learning_system import get_learning_system
from .learning_serializers import (
    UserMerchantMappingSerializer,
    RecordCorrectionSerializer,
    MappingStatsSerializer
)

logger = logging.getLogger(__name__)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def record_correction(request):
    """
    Record a user correction for merchant learning.
    
    POST /api/sms/learn/
    
    Request body:
    {
        "sms_sender": "HDFCBK",
        "original_merchant": "SWIGGY BANGALORE",
        "corrected_merchant_id": 123,
        "category_id": 5
    }
    
    Response:
    {
        "success": true,
        "message": "Correction recorded successfully",
        "mapping": {...},
        "auto_apply_enabled": false
    }
    """
    try:
        serializer = RecordCorrectionSerializer(data=request.data)
        
        if not serializer.is_valid():
            return Response(
                {
                    'success': False,
                    'errors': serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )
        
        data = serializer.validated_data
        
        # Get merchant and category objects
        corrected_merchant = Merchant.objects.get(id=data['corrected_merchant_id'])
        category = Category.objects.get(id=data['category_id'])
        
        # Record the correction using learning system
        learning_system = get_learning_system()
        mapping = learning_system.record_correction(
            user=request.user,
            sms_sender=data['sms_sender'],
            original_merchant=data['original_merchant'],
            corrected_merchant=corrected_merchant,
            category=category
        )
        
        # Serialize the mapping
        mapping_serializer = UserMerchantMappingSerializer(mapping)
        
        return Response({
            'success': True,
            'message': 'Correction recorded successfully',
            'mapping': mapping_serializer.data,
            'auto_apply_enabled': mapping.auto_apply,
            'confirmations_needed': max(0, 3 - mapping.confirmation_count)
        }, status=status.HTTP_201_CREATED)
        
    except Merchant.DoesNotExist:
        return Response(
            {
                'success': False,
                'error': 'Merchant not found'
            },
            status=status.HTTP_404_NOT_FOUND
        )
    except Category.DoesNotExist:
        return Response(
            {
                'success': False,
                'error': 'Category not found'
            },
            status=status.HTTP_404_NOT_FOUND
        )
    except Exception as e:
        logger.error(f"Error recording correction: {e}")
        return Response(
            {
                'success': False,
                'error': str(e)
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_merchant_mappings(request):
    """
    List all merchant mappings for the authenticated user.
    
    GET /api/sms/merchant-mappings/
    
    Query parameters:
    - sms_sender: Filter by SMS sender (optional)
    - auto_apply: Filter by auto_apply status (optional, true/false)
    
    Response:
    {
        "success": true,
        "count": 10,
        "mappings": [...]
    }
    """
    try:
        # Get query parameters
        sms_sender = request.query_params.get('sms_sender')
        auto_apply_param = request.query_params.get('auto_apply')
        
        # Get learning system
        learning_system = get_learning_system()
        
        # Get mappings
        mappings = learning_system.get_user_mappings(
            user=request.user,
            sms_sender=sms_sender
        )
        
        # Filter by auto_apply if specified
        if auto_apply_param is not None:
            auto_apply = auto_apply_param.lower() == 'true'
            mappings = [m for m in mappings if m.auto_apply == auto_apply]
        
        # Serialize
        serializer = UserMerchantMappingSerializer(mappings, many=True)
        
        return Response({
            'success': True,
            'count': len(mappings),
            'mappings': serializer.data
        }, status=status.HTTP_200_OK)
        
    except Exception as e:
        logger.error(f"Error listing merchant mappings: {e}")
        return Response(
            {
                'success': False,
                'error': str(e)
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_merchant_mapping(request, mapping_id):
    """
    Delete a merchant mapping.
    
    DELETE /api/sms/merchant-mappings/<id>/
    
    Response:
    {
        "success": true,
        "message": "Mapping deleted successfully"
    }
    """
    try:
        learning_system = get_learning_system()
        
        deleted = learning_system.delete_mapping(
            user=request.user,
            mapping_id=mapping_id
        )
        
        if deleted:
            return Response({
                'success': True,
                'message': 'Mapping deleted successfully'
            }, status=status.HTTP_200_OK)
        else:
            return Response(
                {
                    'success': False,
                    'error': 'Mapping not found or you do not have permission to delete it'
                },
                status=status.HTTP_404_NOT_FOUND
            )
        
    except Exception as e:
        logger.error(f"Error deleting merchant mapping: {e}")
        return Response(
            {
                'success': False,
                'error': str(e)
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_mapping_stats(request):
    """
    Get statistics about user's learned mappings.
    
    GET /api/sms/merchant-mappings/stats/
    
    Response:
    {
        "success": true,
        "stats": {
            "total_mappings": 15,
            "auto_apply_count": 8,
            "pending_count": 7,
            "total_confirmations": 45,
            "top_mappings": [...]
        }
    }
    """
    try:
        learning_system = get_learning_system()
        
        stats = learning_system.get_mapping_stats(user=request.user)
        
        serializer = MappingStatsSerializer(stats)
        
        return Response({
            'success': True,
            'stats': serializer.data
        }, status=status.HTTP_200_OK)
        
    except Exception as e:
        logger.error(f"Error getting mapping stats: {e}")
        return Response(
            {
                'success': False,
                'error': str(e)
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )
