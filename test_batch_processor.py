"""
Test script for batch SMS processor
Tests batch processing, duplicate detection, and rate limiting
"""

import os
import django
import sys
from datetime import datetime, timedelta
from decimal import Decimal

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from django.utils import timezone
from django.core.cache import cache
from sms_parser.batch_processor import create_batch_processor
from sms_parser.models import SMSMessage, PendingTransaction


def create_test_user():
    """Create or get test user"""
    user, created = User.objects.get_or_create(
        username='batch_test_user',
        defaults={
            'email': 'batch_test@example.com',
            'first_name': 'Batch',
            'last_name': 'Test'
        }
    )
    if created:
        user.set_password('testpass123')
        user.save()
        print(f"✓ Created test user: {user.username}")
    else:
        print(f"✓ Using existing test user: {user.username}")
    return user


def cleanup_test_data(user):
    """Clean up test data"""
    SMSMessage.objects.filter(user=user).delete()
    PendingTransaction.objects.filter(user=user).delete()
    # Clear cache
    cache.clear()
    print("✓ Cleaned up test data")


def generate_test_sms_messages(count=100):
    """Generate test SMS messages"""
    messages = []
    base_time = timezone.now() - timedelta(days=15)
    
    senders = ['HDFCBK', 'ICICIB', 'SBIINB', 'AXISBK', 'PAYTM']
    merchants = ['Swiggy', 'Amazon', 'Uber', 'BigBasket', 'Flipkart']
    
    for i in range(count):
        sender = senders[i % len(senders)]
        merchant = merchants[i % len(merchants)]
        amount = 100 + (i * 10)
        timestamp = base_time + timedelta(hours=i)
        
        message = f"Rs.{amount} debited from A/c XX1234 on {timestamp.strftime('%d-%b-%y')} at {merchant}. Avl Bal: Rs.5000"
        
        messages.append({
            'sender': sender,
            'message': message,
            'timestamp': timestamp
        })
    
    return messages


def test_basic_batch_processing():
    """Test 1: Basic batch processing"""
    print("\n" + "="*60)
    print("TEST 1: Basic Batch Processing")
    print("="*60)
    
    user = create_test_user()
    cleanup_test_data(user)
    
    # Generate 100 test SMS
    sms_messages = generate_test_sms_messages(100)
    print(f"Generated {len(sms_messages)} test SMS messages")
    
    # Create processor
    processor = create_batch_processor(user=user, use_llm=False)
    
    # Process batch
    print("Processing batch...")
    result = processor.process_batch(sms_messages)
    
    # Check results
    assert result['success'], "Batch processing should succeed"
    stats = result['stats']
    
    print(f"\nResults:")
    print(f"  Total SMS: {stats['total']}")
    print(f"  Successful: {stats['successful']}")
    print(f"  Failed: {stats['failed']}")
    print(f"  Duplicates: {stats['duplicates']}")
    print(f"  Pending Review: {stats['pending_review']}")
    print(f"  Processing Time: {stats['processing_time']:.2f}s")
    
    # Verify database records
    sms_count = SMSMessage.objects.filter(user=user).count()
    pending_count = PendingTransaction.objects.filter(user=user).count()
    
    print(f"\nDatabase Records:")
    print(f"  SMS Messages: {sms_count}")
    print(f"  Pending Transactions: {pending_count}")
    
    assert sms_count > 0, "Should have SMS messages in database"
    assert pending_count > 0, "Should have pending transactions in database"
    
    print("\n✓ TEST 1 PASSED")
    return user


def test_duplicate_detection(user):
    """Test 2: Duplicate detection"""
    print("\n" + "="*60)
    print("TEST 2: Duplicate Detection")
    print("="*60)
    
    # Get existing SMS count
    initial_count = SMSMessage.objects.filter(user=user).count()
    print(f"Initial SMS count: {initial_count}")
    
    # Get the first 10 SMS messages from database to replay them
    existing_sms = SMSMessage.objects.filter(user=user).order_by('id')[:10]
    
    # Create duplicate messages with exact same data
    duplicate_messages = []
    for sms in existing_sms:
        duplicate_messages.append({
            'sender': sms.sender,
            'message': sms.message_body,
            'timestamp': sms.received_at
        })
    
    print(f"Attempting to process {len(duplicate_messages)} duplicate messages...")
    
    processor = create_batch_processor(user=user, use_llm=False)
    result = processor.process_batch(duplicate_messages)
    
    stats = result['stats']
    print(f"\nResults:")
    print(f"  Total SMS: {stats['total']}")
    print(f"  Successful: {stats['successful']}")
    print(f"  Duplicates: {stats['duplicates']}")
    
    # Verify no new records were created
    final_count = SMSMessage.objects.filter(user=user).count()
    print(f"Final SMS count: {final_count}")
    
    assert stats['duplicates'] > 0, "Should detect duplicates"
    assert final_count == initial_count, "Should not create duplicate SMS records"
    
    print("\n✓ TEST 2 PASSED")


def test_rate_limiting():
    """Test 3: Rate limiting"""
    print("\n" + "="*60)
    print("TEST 3: Rate Limiting")
    print("="*60)
    
    user = create_test_user()
    cleanup_test_data(user)
    
    # Clear rate limit cache
    cache.delete(f"initial_sync_count_{user.id}")
    
    # Try to sync 4 times (limit is 3 per hour)
    sms_messages = generate_test_sms_messages(10)
    
    for i in range(4):
        processor = create_batch_processor(user=user, use_llm=False)
        result = processor.process_batch(sms_messages)
        
        if i < 3:
            assert result['success'], f"Sync {i+1} should succeed"
            print(f"✓ Sync {i+1}/3 succeeded")
        else:
            assert not result['success'], "Sync 4 should fail due to rate limit"
            assert 'rate limit' in result.get('error', '').lower(), "Should have rate limit error"
            print(f"✓ Sync {i+1} blocked by rate limit: {result.get('error')}")
    
    print("\n✓ TEST 3 PASSED")


def test_large_volume_limiting():
    """Test 4: Large volume limiting"""
    print("\n" + "="*60)
    print("TEST 4: Large Volume Limiting (500 SMS max)")
    print("="*60)
    
    user = create_test_user()
    cleanup_test_data(user)
    
    # Generate 600 SMS (exceeds limit of 500)
    sms_messages = generate_test_sms_messages(600)
    print(f"Generated {len(sms_messages)} test SMS messages (exceeds limit)")
    
    processor = create_batch_processor(user=user, use_llm=False)
    result = processor.process_batch(sms_messages)
    
    stats = result['stats']
    print(f"\nResults:")
    print(f"  Total SMS Processed: {stats['total']}")
    print(f"  Successful: {stats['successful']}")
    
    # Should only process 500 messages
    assert stats['total'] == 500, "Should limit to 500 messages"
    
    print("\n✓ TEST 4 PASSED")


def test_batch_size_processing():
    """Test 5: Batch size processing (50 per batch)"""
    print("\n" + "="*60)
    print("TEST 5: Batch Size Processing")
    print("="*60)
    
    user = create_test_user()
    cleanup_test_data(user)
    
    # Generate 125 SMS (should be processed in 3 batches: 50, 50, 25)
    sms_messages = generate_test_sms_messages(125)
    print(f"Generated {len(sms_messages)} test SMS messages")
    print("Expected batches: 50, 50, 25")
    
    batch_count = 0
    
    def progress_callback(processed, total, successful):
        nonlocal batch_count
        if processed % 50 == 0 or processed == total:
            batch_count += 1
            print(f"  Batch {batch_count}: Processed {processed}/{total} ({successful} successful)")
    
    processor = create_batch_processor(user=user, use_llm=False)
    result = processor.process_batch(sms_messages, progress_callback=progress_callback)
    
    stats = result['stats']
    print(f"\nResults:")
    print(f"  Total Batches: {batch_count}")
    print(f"  Total SMS: {stats['total']}")
    print(f"  Successful: {stats['successful']}")
    
    assert batch_count == 3, "Should process in 3 batches"
    
    print("\n✓ TEST 5 PASSED")


def test_hash_generation():
    """Test 6: SMS hash generation consistency"""
    print("\n" + "="*60)
    print("TEST 6: SMS Hash Generation")
    print("="*60)
    
    user = create_test_user()
    processor = create_batch_processor(user=user, use_llm=False)
    
    # Generate hash for same SMS multiple times
    sender = "HDFCBK"
    message = "Rs.500 debited from A/c XX1234"
    timestamp = timezone.now()
    
    hash1 = processor.generate_sms_hash(sender, message, timestamp)
    hash2 = processor.generate_sms_hash(sender, message, timestamp)
    
    print(f"Hash 1: {hash1[:32]}...")
    print(f"Hash 2: {hash2[:32]}...")
    
    assert hash1 == hash2, "Same SMS should generate same hash"
    print("✓ Hashes match")
    
    # Different timestamp should generate different hash
    timestamp2 = timestamp + timedelta(seconds=1)
    hash3 = processor.generate_sms_hash(sender, message, timestamp2)
    
    print(f"Hash 3 (different time): {hash3[:32]}...")
    assert hash1 != hash3, "Different timestamp should generate different hash"
    print("✓ Different timestamps generate different hashes")
    
    print("\n✓ TEST 6 PASSED")


def run_all_tests():
    """Run all tests"""
    print("\n" + "="*60)
    print("BATCH SMS PROCESSOR TEST SUITE")
    print("="*60)
    
    try:
        # Test 1: Basic batch processing
        user = test_basic_batch_processing()
        
        # Test 2: Duplicate detection
        test_duplicate_detection(user)
        
        # Test 3: Rate limiting
        test_rate_limiting()
        
        # Test 4: Large volume limiting
        test_large_volume_limiting()
        
        # Test 5: Batch size processing
        test_batch_size_processing()
        
        # Test 6: Hash generation
        test_hash_generation()
        
        print("\n" + "="*60)
        print("ALL TESTS PASSED ✓")
        print("="*60)
        
    except AssertionError as e:
        print(f"\n✗ TEST FAILED: {str(e)}")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ ERROR: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    run_all_tests()
