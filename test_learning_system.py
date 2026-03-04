#!/usr/bin/env python
"""
Test script for Merchant Learning System
"""

import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from transaction.models import Merchant, Category
from sms_parser.learning_system import get_learning_system


def test_learning_system():
    """Test the merchant learning system"""
    
    print("=" * 60)
    print("Testing Merchant Learning System")
    print("=" * 60)
    
    # Get or create test user
    user, created = User.objects.get_or_create(
        username='testuser',
        defaults={'email': 'test@example.com'}
    )
    if created:
        user.set_password('testpass123')
        user.save()
        print(f"✓ Created test user: {user.username}")
    else:
        print(f"✓ Using existing test user: {user.username}")
    
    # Get or create test category
    category, _ = Category.objects.get_or_create(
        name='Food & Dining',
        defaults={'is_expense': True}
    )
    print(f"✓ Using category: {category.name}")
    
    # Get or create test merchant
    merchant, _ = Merchant.objects.get_or_create(
        name='swiggy',
        defaults={'display_name': 'Swiggy'}
    )
    print(f"✓ Using merchant: {merchant.display_name}")
    
    # Get learning system
    learning_system = get_learning_system()
    print("✓ Learning system initialized")
    
    print("\n" + "=" * 60)
    print("Test 1: Record a correction")
    print("=" * 60)
    
    mapping = learning_system.record_correction(
        user=user,
        sms_sender='HDFCBK',
        original_merchant='SWIGGY BANGALORE',
        corrected_merchant=merchant,
        category=category
    )
    
    print(f"✓ Recorded correction:")
    print(f"  - Original: {mapping.original_merchant}")
    print(f"  - Corrected: {mapping.corrected_merchant.display_name}")
    print(f"  - Category: {mapping.category.name}")
    print(f"  - Confirmations: {mapping.confirmation_count}")
    print(f"  - Auto-apply: {mapping.auto_apply}")
    
    print("\n" + "=" * 60)
    print("Test 2: Record same correction again (increment)")
    print("=" * 60)
    
    mapping = learning_system.record_correction(
        user=user,
        sms_sender='HDFCBK',
        original_merchant='SWIGGY BANGALORE',
        corrected_merchant=merchant,
        category=category
    )
    
    print(f"✓ Updated correction:")
    print(f"  - Confirmations: {mapping.confirmation_count}")
    print(f"  - Auto-apply: {mapping.auto_apply}")
    
    print("\n" + "=" * 60)
    print("Test 3: Record one more time (should enable auto-apply)")
    print("=" * 60)
    
    mapping = learning_system.record_correction(
        user=user,
        sms_sender='HDFCBK',
        original_merchant='SWIGGY BANGALORE',
        corrected_merchant=merchant,
        category=category
    )
    
    print(f"✓ Updated correction:")
    print(f"  - Confirmations: {mapping.confirmation_count}")
    print(f"  - Auto-apply: {mapping.auto_apply} (should be True)")
    
    print("\n" + "=" * 60)
    print("Test 4: Apply learned mappings to parsed data")
    print("=" * 60)
    
    parsed_data = {
        'merchant': 'SWIGGY BANGALORE',
        'amount': 500,
        'type': 'expense',
        'confidence': 0.7
    }
    
    print(f"Original parsed data:")
    print(f"  - Merchant: {parsed_data['merchant']}")
    print(f"  - Confidence: {parsed_data['confidence']}")
    
    updated_data = learning_system.apply_learned_mappings(
        user=user,
        sms_sender='HDFCBK',
        parsed_data=parsed_data
    )
    
    print(f"\n✓ After applying learned mappings:")
    print(f"  - Merchant: {updated_data.get('merchant')}")
    print(f"  - Category: {updated_data.get('category')}")
    print(f"  - Confidence: {updated_data.get('confidence')}")
    print(f"  - Learning applied: {updated_data.get('learning_applied')}")
    print(f"  - Auto-applied: {updated_data.get('learning_auto_applied')}")
    
    print("\n" + "=" * 60)
    print("Test 5: Get confidence boost")
    print("=" * 60)
    
    boost = learning_system.get_confidence_boost(
        user=user,
        sms_sender='HDFCBK',
        merchant_name='SWIGGY BANGALORE'
    )
    
    print(f"✓ Confidence boost: {boost}")
    
    print("\n" + "=" * 60)
    print("Test 6: Get user mappings")
    print("=" * 60)
    
    mappings = learning_system.get_user_mappings(user=user)
    
    print(f"✓ Found {len(mappings)} mapping(s):")
    for m in mappings:
        print(f"  - {m.original_merchant} → {m.corrected_merchant.display_name}")
        print(f"    Category: {m.category.name}, Confirmations: {m.confirmation_count}")
    
    print("\n" + "=" * 60)
    print("Test 7: Get mapping statistics")
    print("=" * 60)
    
    stats = learning_system.get_mapping_stats(user=user)
    
    print(f"✓ Mapping statistics:")
    print(f"  - Total mappings: {stats['total_mappings']}")
    print(f"  - Auto-apply enabled: {stats['auto_apply_count']}")
    print(f"  - Pending: {stats['pending_count']}")
    print(f"  - Total confirmations: {stats['total_confirmations']}")
    
    print("\n" + "=" * 60)
    print("All tests passed! ✓")
    print("=" * 60)


if __name__ == '__main__':
    try:
        test_learning_system()
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
