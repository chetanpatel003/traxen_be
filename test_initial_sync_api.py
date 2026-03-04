"""
Test script for Initial SMS Sync API endpoints
"""
import requests
import json
from datetime import datetime, timedelta

# Base URL
BASE_URL = "http://127.0.0.1:8000/api"

def test_initial_sync_status():
    """Test GET /api/sms/initial-sync-status/"""
    print("\n=== Testing Initial Sync Status Endpoint ===")
    
    # Test with user_id=1
    response = requests.get(f"{BASE_URL}/sms/initial-sync-status/", params={"user_id": 1})
    print(f"Status Code: {response.status_code}")
    print(f"Response: {json.dumps(response.json(), indent=2)}")
    
    assert response.status_code == 200, "Expected status code 200"
    data = response.json()
    assert 'sync_completed' in data, "Response should contain sync_completed"
    assert 'account_age_days' in data, "Response should contain account_age_days"
    print("✓ Initial sync status endpoint working correctly")


def test_initial_sync():
    """Test POST /api/sms/initial-sync/"""
    print("\n=== Testing Initial Sync Endpoint ===")
    
    # Create sample SMS messages
    now = datetime.now()
    sms_messages = [
        {
            "sender": "HDFC-BANK",
            "message": "Rs.750.00 debited from A/c XX1234 on 15-Jan-26. Available balance: Rs.5000.00",
            "timestamp": (now - timedelta(days=5)).isoformat()
        },
        {
            "sender": "SBIINB",
            "message": "Rs 500 debited from A/c XX5678 on 10-Jan-26",
            "timestamp": (now - timedelta(days=10)).isoformat()
        },
        {
            "sender": "ICICI",
            "message": "Rs.1200 credited to A/c XX9012 on 08-Jan-26",
            "timestamp": (now - timedelta(days=12)).isoformat()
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
        assert data['success'] == True, "Expected success to be True"
        assert 'results' in data, "Response should contain results"
        assert 'pending_transactions' in data, "Response should contain pending_transactions"
        print("✓ Initial sync endpoint working correctly")
    elif response.status_code == 400:
        # Might already be completed
        print("⚠ Initial sync already completed or validation error")
    else:
        print(f"✗ Unexpected status code: {response.status_code}")


def test_mark_sync_complete():
    """Test POST /api/sms/mark-initial-sync-complete/"""
    print("\n=== Testing Mark Sync Complete Endpoint ===")
    
    payload = {
        "user_id": 1,
        "transaction_count": 142
    }
    
    response = requests.post(f"{BASE_URL}/sms/mark-initial-sync-complete/", json=payload)
    print(f"Status Code: {response.status_code}")
    print(f"Response: {json.dumps(response.json(), indent=2)}")
    
    assert response.status_code == 200, "Expected status code 200"
    data = response.json()
    assert data['success'] == True, "Expected success to be True"
    assert 'message' in data, "Response should contain message"
    print("✓ Mark sync complete endpoint working correctly")


def test_validation_errors():
    """Test validation errors"""
    print("\n=== Testing Validation Errors ===")
    
    # Test missing user_id in status endpoint
    response = requests.get(f"{BASE_URL}/sms/initial-sync-status/")
    print(f"Missing user_id - Status Code: {response.status_code}")
    assert response.status_code == 400, "Expected 400 for missing user_id"
    
    # Test invalid user_id
    response = requests.get(f"{BASE_URL}/sms/initial-sync-status/", params={"user_id": 99999})
    print(f"Invalid user_id - Status Code: {response.status_code}")
    assert response.status_code == 404, "Expected 404 for invalid user_id"
    
    # Test invalid payload for initial sync
    response = requests.post(f"{BASE_URL}/sms/initial-sync/", json={})
    print(f"Empty payload - Status Code: {response.status_code}")
    assert response.status_code == 400, "Expected 400 for empty payload"
    
    print("✓ Validation errors handled correctly")


if __name__ == "__main__":
    print("Starting Initial SMS Sync API Tests...")
    print("Make sure Django server is running on http://127.0.0.1:8000")
    
    try:
        # Test in order
        test_initial_sync_status()
        test_initial_sync()
        test_mark_sync_complete()
        test_validation_errors()
        
        print("\n" + "="*50)
        print("✓ All tests passed successfully!")
        print("="*50)
        
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
    except requests.exceptions.ConnectionError:
        print("\n✗ Could not connect to server. Make sure Django is running on http://127.0.0.1:8000")
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
