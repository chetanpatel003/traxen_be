#!/usr/bin/env python
"""
Quick fix script to ensure all users have an active account.
This is required for approving pending transactions.

Usage:
    python fix_missing_accounts.py
"""

import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from account.models import Account


def fix_missing_accounts():
    """Create default accounts for users who don't have any active accounts."""
    
    print("🔍 Checking for users without active accounts...")
    
    users = User.objects.all()
    fixed_count = 0
    
    for user in users:
        # Check if user has any active accounts
        active_accounts = Account.objects.filter(user=user, is_active=True)
        
        if active_accounts.count() == 0:
            print(f"\n⚠️  User '{user.username}' (ID: {user.id}) has no active accounts")
            
            # Check if they have any inactive accounts
            inactive_accounts = Account.objects.filter(user=user, is_active=False)
            
            if inactive_accounts.count() > 0:
                # Activate the first inactive account
                account = inactive_accounts.first()
                account.is_active = True
                account.save()
                print(f"✅ Activated existing account: {account.name} (ID: {account.id})")
                fixed_count += 1
            else:
                # Create a new default account
                # Get or create a default account type
                from account.models import AccountType
                account_type, _ = AccountType.objects.get_or_create(
                    name="Bank",
                    defaults={'description': 'Bank Account'}
                )
                
                account = Account.objects.create(
                    user=user,
                    name="Main Account",
                    type=account_type,
                    current_balance=0,
                    is_active=True
                )
                print(f"✅ Created new account: {account.name} (ID: {account.id})")
                fixed_count += 1
        else:
            print(f"✓ User '{user.username}' (ID: {user.id}) has {active_accounts.count()} active account(s)")
    
    print(f"\n{'='*60}")
    print(f"✅ Fixed {fixed_count} user(s)")
    print(f"{'='*60}")


if __name__ == '__main__':
    fix_missing_accounts()
