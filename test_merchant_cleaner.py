"""
Test script for EnhancedMerchantCleaner and alias functionality
"""

import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from sms_parser.merchant_cleaner import get_merchant_cleaner
from transaction.models import Merchant, MerchantAlias
from sms_parser.transaction_creator import find_or_create_merchant_with_alias


def test_merchant_cleaner():
    """Test the EnhancedMerchantCleaner"""
    print("=" * 60)
    print("Testing EnhancedMerchantCleaner")
    print("=" * 60)
    
    cleaner = get_merchant_cleaner()
    
    test_cases = [
        ("SWIGGY ONLINE PVT LTD", "Swiggy"),
        ("Amazon India Pvt Ltd", "Amazon India"),
        ("UBER INDIA SYSTEMS PRIVATE LIMITED", "Uber India Systems"),
        ("Zomato Avl Bal Rs.5000", "Zomato"),
        ("FLIPKART INTERNET PVT. LTD.", "Flipkart Internet"),
        ("McDonald's Restaurant", "Mcdonald's Restaurant"),
        ("HDFC BANK LTD", "Hdfc Bank"),
        ("Starbucks Coffee Company Inc.", "Starbucks Coffee Company"),
        ("Netflix Online Subscription", "Netflix Subscription"),
        ("AMAZON PAY INDIA PVT LTD Avl Bal 1234.56", "Amazon Pay India"),
    ]
    
    print("\nCleaning Test Cases:")
    print("-" * 60)
    for raw, expected in test_cases:
        cleaned = cleaner.clean_merchant_name(raw)
        status = "✓" if cleaned == expected else "✗"
        print(f"{status} '{raw}' -> '{cleaned}'")
        if cleaned != expected:
            print(f"  Expected: '{expected}'")
    
    print("\n" + "=" * 60)
    print("Testing Similarity Matching")
    print("=" * 60)
    
    existing_names = ["Swiggy", "Amazon", "Flipkart", "Zomato", "Uber"]
    test_variations = [
        ("SWIGGY ONLINE", "Swiggy"),
        ("Amazon India", "Amazon"),
        ("FLIPKART", "Flipkart"),
        ("Zomato Food", "Zomato"),
        ("UBER INDIA", "Uber"),
    ]
    
    print("\nSimilarity Matching:")
    print("-" * 60)
    for variation, expected_match in test_variations:
        matches = cleaner.find_similar_names(variation, existing_names, threshold=0.7)
        if matches:
            best_match, score = matches[0]
            status = "✓" if best_match == expected_match else "✗"
            print(f"{status} '{variation}' -> '{best_match}' (score: {score:.2f})")
        else:
            print(f"✗ '{variation}' -> No match found")


def test_merchant_alias_creation():
    """Test merchant alias creation and lookup"""
    print("\n" + "=" * 60)
    print("Testing Merchant Alias Creation")
    print("=" * 60)
    
    # Clean up any existing test data
    Merchant.objects.filter(name__icontains='test_merchant').delete()
    
    # Test 1: Create a merchant with variations
    print("\nTest 1: Creating merchant with variations")
    print("-" * 60)
    
    variations = [
        "SWIGGY ONLINE PVT LTD",
        "Swiggy Online",
        "SWIGGY",
        "Swiggy Food Delivery",
    ]
    
    merchants = []
    for variation in variations:
        merchant = find_or_create_merchant_with_alias(variation)
        merchants.append(merchant)
        print(f"Created/Found: {merchant.display_name} (ID: {merchant.id})")
    
    # Check if all variations point to the same merchant
    unique_ids = set(m.id for m in merchants)
    if len(unique_ids) == 1:
        print(f"✓ All variations correctly mapped to same merchant (ID: {unique_ids.pop()})")
    else:
        print(f"✗ Variations mapped to different merchants: {unique_ids}")
    
    # Test 2: Check alias count
    print("\nTest 2: Checking alias count")
    print("-" * 60)
    canonical_merchant = merchants[0]
    alias_count = MerchantAlias.objects.filter(canonical_merchant=canonical_merchant).count()
    print(f"Aliases created: {alias_count}")
    
    # List all aliases
    aliases = MerchantAlias.objects.filter(canonical_merchant=canonical_merchant)
    for alias in aliases:
        print(f"  - {alias.alias} (confidence: {alias.confidence:.2f})")
    
    # Test 3: Lookup by alias
    print("\nTest 3: Looking up by alias")
    print("-" * 60)
    test_lookup = "swiggy online"
    found_merchant = MerchantAlias.find_canonical_merchant(test_lookup)
    if found_merchant:
        print(f"✓ Found merchant: {found_merchant.display_name} (ID: {found_merchant.id})")
    else:
        print(f"✗ Could not find merchant for '{test_lookup}'")


def test_integration():
    """Test full integration with transaction creator"""
    print("\n" + "=" * 60)
    print("Testing Integration")
    print("=" * 60)
    
    # Test creating merchants with similar names
    test_merchants = [
        "Amazon Pay India Pvt Ltd",
        "AMAZON PAY INDIA",
        "Amazon Pay",
    ]
    
    print("\nCreating merchants with similar names:")
    print("-" * 60)
    
    created_merchants = []
    for name in test_merchants:
        merchant = find_or_create_merchant_with_alias(name)
        created_merchants.append(merchant)
        print(f"'{name}' -> {merchant.display_name} (ID: {merchant.id})")
    
    # Check if they're all the same
    unique_ids = set(m.id for m in created_merchants)
    if len(unique_ids) == 1:
        print(f"\n✓ All similar names correctly merged to one merchant")
    else:
        print(f"\n✗ Similar names created separate merchants: {unique_ids}")
    
    # Show statistics
    print("\n" + "=" * 60)
    print("Statistics")
    print("=" * 60)
    total_merchants = Merchant.objects.count()
    total_aliases = MerchantAlias.objects.count()
    print(f"Total Merchants: {total_merchants}")
    print(f"Total Aliases: {total_aliases}")
    print(f"Average aliases per merchant: {total_aliases / max(total_merchants, 1):.2f}")


if __name__ == "__main__":
    print("\n" + "=" * 60)
    print("MERCHANT CLEANER AND ALIAS SYSTEM TEST")
    print("=" * 60)
    
    try:
        test_merchant_cleaner()
        test_merchant_alias_creation()
        test_integration()
        
        print("\n" + "=" * 60)
        print("ALL TESTS COMPLETED")
        print("=" * 60)
        
    except Exception as e:
        print(f"\n✗ Error during testing: {e}")
        import traceback
        traceback.print_exc()
