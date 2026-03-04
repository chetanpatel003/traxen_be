"""
Test script for Initial SMS Sync API with realistic SMS messages
"""
import requests
import json
from datetime import datetime, timedelta

# Base URL
BASE_URL = "http://127.0.0.1:8000/api"

def test_initial_sync_with_realistic_sms():
    """Test POST /api/sms/initial-sync/ with realistic SMS messages"""
    print("\n=== Testing Initial Sync with Realistic SMS ===")
    
    # Create realistic SMS messages that should parse correctly
    now = datetime.now()
    sms_messages = [
        {
            "sender": "HDFCBK",
            "message": "Rs.750.00 debited from A/c XX1234 on 15-Jan-26 at Swiggy. Available balance: Rs.5000.00",
            "timestamp": (now - timedelta(days=5)).isoformat()
        },
        {
            "sender": "SBIINB",
            "message": "Dear Customer, Rs 500.00 debited from your A/c XX5678 on 10-Jan-26 for Amazon purchase",
            "timestamp": (now - timedelta(days=10)).isoformat()
        },
        {
            "sender": "ICICIB",
            "message": "Rs.1200.00 credited to your A/c XX9012 on 08-Jan-26. Salary credit.",
            "timestamp": (now - timedelta(days=12)).isoformat()
        },
        {
            "sender": "HDFCBK",
            "message": "INR 350 spent at ZOMATO on 05-Jan-26 using Card XX3456",
            "timestamp": (now - timedelta(days=15)).isoformat()
        },
        {
            "sender": "AXISBK",
            "message": "Rs 2500 debited from A/c XX7890 on 03-Jan-26 for BigBasket",
            "timestamp": (now - timedelta(days=17)).isoformat()
        }
    ]
    
    payload = {
        "user_id": 1,
        "sms_messages": sms_messages,
        "is_initial_sync": True
    }
    
    response = requests.post(f"{BASE_URL}/sms/initial-sync/", json=payload)
    print(f"Status Code: {response.status_code}")
    print(f"Response: {json.dumps(response.json(), indent=2)}")
    
    if response.status_code == 200:
        data = response.json()
        print(f"\n✓ Successfully processed {data['results']['successful']} out of {data['results']['total_sms']} SMS messages")
        print(f"  - Pending transactions: {data['results']['pending_review']}")
        print(f"  - Failed: {data['results']['failed']}")
        print(f"  - Duplicates: {data['results']['duplicates']}")
        
        if data['pending_transactions']:
            print(f"\n  Sample pending transaction:")
            txn = data['pending_transactions'][0]
            print(f"    Amount: ₹{txn['amount']}")
            print(f"    Merchant: {txn['merchant']}")
            print(f"    Category: {txn['category']}")
            print(f"    Confidence: {txn['confidence']:.2f}")
    elif response.status_code == 400:
        print("⚠ Initial sync already completed")
        # Reset it for testing
        print("\nResetting initial sync status...")
        reset_response = requests.post(
            f"{BASE_URL}/sms/mark-initial-sync-complete/",
            json={"user_id": 1, "transaction_count": 0}
        )
        if reset_response.status_code == 200:
            # Update profile to mark as not completed
            print("Note: You may need to manually reset initial_sync_completed in the database")
    else:
        print(f"✗ Unexpected status code: {response.status_code}")


def test_check_pending_transactions():
    """Check pending transactions after sync"""
    print("\n=== Checking Pending Transactions ===")
    
    response = requests.get(f"{BASE_URL}/sms/pending/", params={"user_id": 1})
    print(f"Status Code: {response.status_code}")
    
    if response.status_code == 200:
        data = response.json()
        print(f"Total pending transactions: {len(data.get('results', []))}")
        
        if data.get('results'):
            print("\nPending transactions:")
            for txn in data['results'][:5]:  # Show first 5
                print(f"  - ₹{txn['amount']} at {txn.get('merchant_raw', 'Unknown')} (Confidence: {txn['overall_confidence']:.2f})")
    else:
        print(f"Could not fetch pending transactions: {response.status_code}")


if __name__ == "__main__":
    print("Starting Realistic Initial SMS Sync Test...")
    print("Make sure Django server is running on http://127.0.0.1:8000")
    
    try:
        test_initial_sync_with_realistic_sms()
        test_check_pending_transactions()
        
        print("\n" + "="*50)
        print("✓ Test completed!")
        print("="*50)
        
    except requests.exceptions.ConnectionError:
        print("\n✗ Could not connect to server. Make sure Django is running on http://127.0.0.1:8000")
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
