#!/usr/bin/env python
"""
Test script to generate a token and test the authentication endpoint
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from api.authentication import generate_token
import requests

# Get user 46
try:
    user = User.objects.get(id=46)
    print(f"✅ Found user: {user.username} (ID: {user.id})")
    
    # Generate token
    token = generate_token(user)
    print(f"🔐 Generated token: {token[:50]}...")
    
    # Test the API with the token
    url = "http://localhost:8000/api/transactions/200/"
    headers = {
        "Authorization": f"Token {token}",
        "Content-Type": "application/json"
    }
    
    print(f"\n📤 Testing PUT request to: {url}")
    print(f"📋 Headers: Authorization: Token {token[:20]}...")
    
    response = requests.put(
        url,
        headers=headers,
        json={"description": "Test update"}
    )
    
    print(f"\n📥 Response status: {response.status_code}")
    print(f"📦 Response body: {response.text[:200]}")
    
except User.DoesNotExist:
    print("❌ User 46 not found")
except Exception as e:
    print(f"❌ Error: {e}")
