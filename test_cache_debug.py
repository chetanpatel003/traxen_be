"""
Debug script to test Django cache
"""

import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.core.cache import cache
from django.conf import settings

print("Cache Backend:", settings.CACHES)
print("\nTesting cache...")

# Test set and get
cache.set('test_key', 'test_value', 60)
result = cache.get('test_key')

print(f"Set: 'test_key' = 'test_value'")
print(f"Get: 'test_key' = '{result}'")

if result == 'test_value':
    print("\n✓ Cache is working correctly")
else:
    print("\n✗ Cache is NOT working")

# Clean up
cache.delete('test_key')
