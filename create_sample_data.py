#!/usr/bin/env python3
"""
Create sample data for testing the React Native app with Django backend
"""
import os
import sys
import django
from datetime import datetime, timedelta
from decimal import Decimal

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from django.contrib.auth.models import User
from account.models import Account, AccountType
from transaction.models import Transaction, Category

def create_sample_data():
    print("Creating sample data...")
    
    # Get or create user
    user, created = User.objects.get_or_create(
        username='testuser',
        defaults={
            'email': 'test@example.com',
            'first_name': 'Test',
            'last_name': 'User'
        }
    )
    if created:
        user.set_password('testpass123')
        user.save()
        print(f"✓ Created user: {user.username}")
    else:
        print(f"✓ Using existing user: {user.username}")
    
    # Create account types
    bank_type, _ = AccountType.objects.get_or_create(
        name='Bank Account',
        defaults={
            'description': 'Bank savings/current account',
            'icon': '🏦'
        }
    )
    
    credit_type, _ = AccountType.objects.get_or_create(
        name='Credit Card',
        defaults={
            'description': 'Credit card account',
            'icon': '💳'
        }
    )
    
    wallet_type, _ = AccountType.objects.get_or_create(
        name='Digital Wallet',
        defaults={
            'description': 'UPI/Digital wallet',
            'icon': '📱'
        }
    )
    
    # Create sample accounts
    accounts_data = [
        {'name': 'HDFC Bank', 'type': bank_type, 'balance': '25000.00'},
        {'name': 'ICICI Bank', 'type': bank_type, 'balance': '15000.00'},
        {'name': 'SBI Account', 'type': bank_type, 'balance': '8000.00'},
        {'name': 'HDFC Credit Card', 'type': credit_type, 'balance': '-5000.00'},
        {'name': 'Paytm Wallet', 'type': wallet_type, 'balance': '500.00'},
    ]
    
    accounts = []
    for acc_data in accounts_data:
        account, created = Account.objects.get_or_create(
            user=user,
            name=acc_data['name'],
            defaults={
                'type': acc_data['type'],
                'current_balance': Decimal(acc_data['balance']),
                'is_active': True
            }
        )
        accounts.append(account)
        if created:
            print(f"✓ Created account: {account.name}")
    
    # Get categories
    food_cat = Category.objects.get(name='Food & Dining')
    transport_cat = Category.objects.get(name='Transportation')
    shopping_cat = Category.objects.get(name='Shopping')
    salary_cat = Category.objects.get(name='Salary')
    entertainment_cat = Category.objects.get(name='Entertainment')
    
    # Create sample transactions
    transactions_data = [
        # Recent transactions (last 7 days)
        {'account': accounts[0], 'category': salary_cat, 'type': 'income', 'amount': '75000.00', 'description': 'Monthly Salary', 'days_ago': 1},
        {'account': accounts[0], 'category': food_cat, 'type': 'expense', 'amount': '450.00', 'description': 'Zomato Order', 'days_ago': 0},
        {'account': accounts[1], 'category': transport_cat, 'type': 'expense', 'amount': '180.00', 'description': 'Uber Ride', 'days_ago': 0},
        {'account': accounts[0], 'category': food_cat, 'type': 'expense', 'amount': '520.00', 'description': 'Swiggy Order', 'days_ago': 1},
        {'account': accounts[2], 'category': shopping_cat, 'type': 'expense', 'amount': '1240.00', 'description': 'Amazon Purchase', 'days_ago': 2},
        {'account': accounts[1], 'category': entertainment_cat, 'type': 'expense', 'amount': '299.00', 'description': 'Netflix Subscription', 'days_ago': 3},
        {'account': accounts[0], 'category': food_cat, 'type': 'expense', 'amount': '850.00', 'description': 'Grocery Shopping', 'days_ago': 4},
        {'account': accounts[3], 'category': shopping_cat, 'type': 'expense', 'amount': '2500.00', 'description': 'Electronics Purchase', 'days_ago': 5},
        {'account': accounts[0], 'category': transport_cat, 'type': 'expense', 'amount': '2000.00', 'description': 'Fuel', 'days_ago': 6},
        {'account': accounts[1], 'category': food_cat, 'type': 'expense', 'amount': '650.00', 'description': 'Restaurant Bill', 'days_ago': 7},
        
        # Older transactions (this month)
        {'account': accounts[0], 'category': food_cat, 'type': 'expense', 'amount': '320.00', 'description': 'Coffee Shop', 'days_ago': 10},
        {'account': accounts[1], 'category': transport_cat, 'type': 'expense', 'amount': '150.00', 'description': 'Metro Card Recharge', 'days_ago': 12},
        {'account': accounts[0], 'category': shopping_cat, 'type': 'expense', 'amount': '890.00', 'description': 'Flipkart Order', 'days_ago': 15},
        {'account': accounts[2], 'category': entertainment_cat, 'type': 'expense', 'amount': '500.00', 'description': 'Movie Tickets', 'days_ago': 18},
        {'account': accounts[0], 'category': food_cat, 'type': 'expense', 'amount': '1200.00', 'description': 'Monthly Groceries', 'days_ago': 20},
    ]
    
    created_count = 0
    for trans_data in transactions_data:
        transaction_date = datetime.now() - timedelta(days=trans_data['days_ago'])
        
        transaction, created = Transaction.objects.get_or_create(
            user=user,
            account=trans_data['account'],
            category=trans_data['category'],
            transaction_type=trans_data['type'],
            amount=Decimal(trans_data['amount']),
            description=trans_data['description'],
            date=transaction_date,
            defaults={
                'is_auto': False,
                'is_recurring': False
            }
        )
        
        if created:
            created_count += 1
    
    print(f"✓ Created {created_count} transactions")
    
    # Print summary
    print("\n" + "="*50)
    print("SAMPLE DATA CREATED SUCCESSFULLY!")
    print("="*50)
    print(f"User: {user.username}")
    print(f"Accounts: {Account.objects.filter(user=user).count()}")
    print(f"Transactions: {Transaction.objects.filter(user=user).count()}")
    print(f"Categories: {Category.objects.count()}")
    
    # Print account balances
    print("\nAccount Balances:")
    for account in Account.objects.filter(user=user):
        print(f"  {account.name}: ₹{account.current_balance}")
    
    print("\nYou can now test the React Native app with live data!")
    print("API Base URL: http://192.168.1.6:8000")
    print("Test user: testuser / testpass123")

if __name__ == '__main__':
    create_sample_data()