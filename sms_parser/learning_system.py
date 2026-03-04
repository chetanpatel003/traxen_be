"""
Merchant Learning System - Learn from user corrections to improve parsing accuracy
"""

import logging
from typing import Dict, Optional, Any
from decimal import Decimal

from django.contrib.auth.models import User
from transaction.models import Merchant, Category, UserMerchantMapping

logger = logging.getLogger(__name__)


class MerchantLearningSystem:
    """
    Learn from user corrections to improve future parsing accuracy.
    
    Features:
    - Records user corrections for merchant names and categories
    - Auto-applies learned mappings after 3+ confirmations
    - Boosts confidence scores for learned merchants
    - User-specific learning (different users can have different preferences)
    """
    
    CONFIDENCE_BOOST = 0.15  # Boost confidence by 15% for learned merchants
    AUTO_APPLY_THRESHOLD = 3  # Auto-apply after 3 confirmations
    
    def __init__(self):
        """Initialize the learning system"""
        pass
    
    def record_correction(
        self,
        user: User,
        sms_sender: str,
        original_merchant: str,
        corrected_merchant: Merchant,
        category: Category
    ) -> UserMerchantMapping:
        """
        Record a user correction for future learning.
        
        Args:
            user: User who made the correction
            sms_sender: SMS sender identifier (e.g., bank code)
            original_merchant: Original merchant name from SMS
            corrected_merchant: User's corrected merchant object
            category: User's preferred category
            
        Returns:
            UserMerchantMapping object
        """
        try:
            # Normalize the original merchant name for consistent matching
            normalized_original = Merchant.normalize_name(original_merchant)
            
            # Try to find existing mapping
            mapping, created = UserMerchantMapping.objects.get_or_create(
                user=user,
                sms_sender=sms_sender,
                original_merchant=normalized_original,
                defaults={
                    'corrected_merchant': corrected_merchant,
                    'category': category,
                    'confirmation_count': 1,
                    'auto_apply': False
                }
            )
            
            if not created:
                # Update existing mapping
                mapping.corrected_merchant = corrected_merchant
                mapping.category = category
                mapping.increment_confirmation()
                logger.info(
                    f"Updated merchant mapping for {user.username}: "
                    f"{original_merchant} → {corrected_merchant.display_name} "
                    f"(confirmations: {mapping.confirmation_count})"
                )
            else:
                logger.info(
                    f"Created new merchant mapping for {user.username}: "
                    f"{original_merchant} → {corrected_merchant.display_name}"
                )
            
            return mapping
            
        except Exception as e:
            logger.error(f"Error recording correction: {e}")
            raise
    
    def apply_learned_mappings(
        self,
        user: User,
        sms_sender: str,
        parsed_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Apply learned corrections to parsed data.
        
        Args:
            user: User for whom to apply learned mappings
            sms_sender: SMS sender identifier
            parsed_data: Parsed transaction data from parser
            
        Returns:
            Updated parsed data with learned corrections applied
        """
        try:
            merchant_raw = parsed_data.get('merchant')
            if not merchant_raw:
                return parsed_data
            
            # Normalize merchant name for lookup
            normalized_merchant = Merchant.normalize_name(merchant_raw)
            
            # Look for learned mapping
            mapping = UserMerchantMapping.objects.filter(
                user=user,
                sms_sender=sms_sender,
                original_merchant=normalized_merchant
            ).first()
            
            if mapping:
                # Apply learned correction
                parsed_data['merchant'] = mapping.corrected_merchant.display_name
                parsed_data['merchant_obj'] = mapping.corrected_merchant
                parsed_data['category'] = mapping.category.name
                parsed_data['category_obj'] = mapping.category
                
                # Boost confidence if auto-apply is enabled
                if mapping.auto_apply:
                    original_confidence = parsed_data.get('confidence', 0.0)
                    boosted_confidence = min(original_confidence + self.CONFIDENCE_BOOST, 1.0)
                    parsed_data['confidence'] = boosted_confidence
                    parsed_data['learning_applied'] = True
                    parsed_data['learning_auto_applied'] = True
                    
                    logger.info(
                        f"Auto-applied learned mapping for {user.username}: "
                        f"{merchant_raw} → {mapping.corrected_merchant.display_name} "
                        f"(confidence boosted: {original_confidence:.2f} → {boosted_confidence:.2f})"
                    )
                else:
                    parsed_data['learning_applied'] = True
                    parsed_data['learning_auto_applied'] = False
                    
                    logger.info(
                        f"Applied learned mapping for {user.username}: "
                        f"{merchant_raw} → {mapping.corrected_merchant.display_name} "
                        f"(not auto-applied yet, confirmations: {mapping.confirmation_count})"
                    )
            
            return parsed_data
            
        except Exception as e:
            logger.error(f"Error applying learned mappings: {e}")
            # Return original data if error occurs
            return parsed_data
    
    def get_confidence_boost(
        self,
        user: User,
        sms_sender: str,
        merchant_name: str
    ) -> float:
        """
        Get confidence boost for a learned merchant.
        
        Args:
            user: User to check for learned mappings
            sms_sender: SMS sender identifier
            merchant_name: Merchant name to check
            
        Returns:
            Confidence boost value (0.0 to CONFIDENCE_BOOST)
        """
        try:
            normalized_merchant = Merchant.normalize_name(merchant_name)
            
            mapping = UserMerchantMapping.objects.filter(
                user=user,
                sms_sender=sms_sender,
                original_merchant=normalized_merchant
            ).first()
            
            if mapping and mapping.auto_apply:
                return self.CONFIDENCE_BOOST
            
            return 0.0
            
        except Exception as e:
            logger.error(f"Error getting confidence boost: {e}")
            return 0.0
    
    def get_user_mappings(
        self,
        user: User,
        sms_sender: Optional[str] = None
    ) -> list:
        """
        Get all learned mappings for a user.
        
        Args:
            user: User to get mappings for
            sms_sender: Optional filter by SMS sender
            
        Returns:
            List of UserMerchantMapping objects
        """
        try:
            queryset = UserMerchantMapping.objects.filter(user=user)
            
            if sms_sender:
                queryset = queryset.filter(sms_sender=sms_sender)
            
            return list(queryset.select_related(
                'corrected_merchant',
                'category'
            ).order_by('-last_confirmed'))
            
        except Exception as e:
            logger.error(f"Error getting user mappings: {e}")
            return []
    
    def delete_mapping(
        self,
        user: User,
        mapping_id: int
    ) -> bool:
        """
        Delete a learned mapping.
        
        Args:
            user: User who owns the mapping
            mapping_id: ID of mapping to delete
            
        Returns:
            True if deleted, False otherwise
        """
        try:
            mapping = UserMerchantMapping.objects.filter(
                id=mapping_id,
                user=user
            ).first()
            
            if mapping:
                logger.info(
                    f"Deleting merchant mapping for {user.username}: "
                    f"{mapping.original_merchant} → {mapping.corrected_merchant.display_name}"
                )
                mapping.delete()
                return True
            
            return False
            
        except Exception as e:
            logger.error(f"Error deleting mapping: {e}")
            return False
    
    def get_mapping_stats(self, user: User) -> Dict[str, Any]:
        """
        Get statistics about user's learned mappings.
        
        Args:
            user: User to get stats for
            
        Returns:
            Dictionary with statistics
        """
        try:
            mappings = UserMerchantMapping.objects.filter(user=user)
            
            total_mappings = mappings.count()
            auto_apply_count = mappings.filter(auto_apply=True).count()
            total_confirmations = sum(m.confirmation_count for m in mappings)
            
            # Get most confirmed mappings
            top_mappings = list(
                mappings.select_related('corrected_merchant', 'category')
                .order_by('-confirmation_count')[:5]
            )
            
            return {
                'total_mappings': total_mappings,
                'auto_apply_count': auto_apply_count,
                'pending_count': total_mappings - auto_apply_count,
                'total_confirmations': total_confirmations,
                'top_mappings': [
                    {
                        'original': m.original_merchant,
                        'corrected': m.corrected_merchant.display_name,
                        'category': m.category.name,
                        'confirmations': m.confirmation_count,
                        'auto_apply': m.auto_apply
                    }
                    for m in top_mappings
                ]
            }
            
        except Exception as e:
            logger.error(f"Error getting mapping stats: {e}")
            return {
                'total_mappings': 0,
                'auto_apply_count': 0,
                'pending_count': 0,
                'total_confirmations': 0,
                'top_mappings': []
            }


# Singleton instance
_learning_system = None


def get_learning_system() -> MerchantLearningSystem:
    """Get or create learning system instance"""
    global _learning_system
    if _learning_system is None:
        _learning_system = MerchantLearningSystem()
    return _learning_system
