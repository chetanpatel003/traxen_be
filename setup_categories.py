#!/usr/bin/env python
"""
Setup generic categories and assign them to transactions
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from transaction.models import Category, Transaction
from django.contrib.auth.models import User

# Define comprehensive categories
CATEGORIES = {
    # Expense Categories
    'Rent': {
        'is_expense': True,
        'icon': '🏠',
        'description': 'House rent, lease, society maintenance',
        'keywords': ['rent', 'landlord', 'lease', 'maintenance charges']
    },
    'EMI': {
        'is_expense': True,
        'icon': '💳',
        'description': 'Loan and credit-card instalments',
        'keywords': ['emi', 'loan', 'instalment', 'installment', 'mortgage']
    },
    'Insurance': {
        'is_expense': True,
        'icon': '🛡️',
        'description': 'Life, health and vehicle insurance',
        'keywords': ['insurance', 'lic', 'mediclaim', 'term plan']
    },
    'Groceries': {
        'is_expense': True,
        'icon': '🛒',
        'description': 'Supermarkets, kirana, daily provisions',
        'keywords': ['grocery', 'groceries', 'supermarket', 'bigbasket', 'blinkit', 'zepto',
                     'dmart', 'jiomart', 'kirana', 'provision', 'vegetables', 'fruits']
    },
    'Food & Dining': {
        'is_expense': True,
        'icon': '🍽️',
        'description': 'Restaurants, cafes, food delivery',
        'keywords': ['restaurant', 'food', 'zomato', 'swiggy', 'cafe', 'dining', 'meal']
    },
    'Transportation': {
        'is_expense': True,
        'icon': '🚗',
        'description': 'Fuel, taxi, public transport, vehicle maintenance',
        'keywords': ['uber', 'ola', 'fuel', 'petrol', 'diesel', 'metro', 'bus', 'taxi', 'parking']
    },
    'Shopping': {
        'is_expense': True,
        'icon': '🛍️',
        'description': 'Clothing, electronics, online shopping',
        'keywords': ['amazon', 'flipkart', 'myntra', 'shopping', 'mall', 'store', 'retail']
    },
    'Bills & Utilities': {
        'is_expense': True,
        'icon': '💡',
        'description': 'Electricity, water, internet, phone bills',
        'keywords': ['electricity', 'water', 'internet', 'broadband', 'mobile', 'recharge', 'bill', 'utility']
    },
    'Entertainment': {
        'is_expense': True,
        'icon': '🎬',
        'description': 'Movies, streaming, games, events',
        'keywords': ['netflix', 'prime', 'spotify', 'movie', 'cinema', 'game', 'entertainment', 'ticket']
    },
    'Healthcare': {
        'is_expense': True,
        'icon': '🏥',
        'description': 'Medical, pharmacy, insurance',
        'keywords': ['hospital', 'doctor', 'pharmacy', 'medicine', 'medical', 'health', 'clinic']
    },
    'Education': {
        'is_expense': True,
        'icon': '📚',
        'description': 'Courses, books, tuition',
        'keywords': ['course', 'book', 'education', 'tuition', 'school', 'college', 'learning']
    },
    'Travel': {
        'is_expense': True,
        'icon': '✈️',
        'description': 'Flights, hotels, vacation',
        'keywords': ['flight', 'hotel', 'booking', 'travel', 'vacation', 'trip', 'makemytrip']
    },
    'Investment': {
        'is_expense': True,
        'icon': '📈',
        'description': 'Stocks, mutual funds, SIP',
        'keywords': ['sip', 'mutual fund', 'stock', 'investment', 'zerodha', 'groww']
    },
    'Transfer': {
        'is_expense': True,
        'icon': '💸',
        'description': 'Money transfers, UPI payments',
        'keywords': ['transfer', 'sent', 'upi', 'paytm', 'gpay', 'phonepe']
    },
    'General Expense': {
        'is_expense': True,
        'icon': '💰',
        'description': 'Other expenses',
        'keywords': []
    },
    
    # Income Categories
    'Salary': {
        'is_expense': False,
        'icon': '💼',
        'description': 'Monthly salary, wages',
        'keywords': ['salary', 'wage', 'payroll']
    },
    'Business Income': {
        'is_expense': False,
        'icon': '🏢',
        'description': 'Business revenue, freelance',
        'keywords': ['business', 'freelance', 'client', 'invoice']
    },
    'Investment Returns': {
        'is_expense': False,
        'icon': '📊',
        'description': 'Dividends, interest, capital gains',
        'keywords': ['dividend', 'interest', 'profit', 'return']
    },
    'Refund': {
        'is_expense': False,
        'icon': '↩️',
        'description': 'Refunds, cashback',
        'keywords': ['refund', 'cashback', 'reversal']
    },
    'Gift': {
        'is_expense': False,
        'icon': '🎁',
        'description': 'Gifts received, monetary gifts',
        'keywords': ['gift', 'received']
    },
    'Other Income': {
        'is_expense': False,
        'icon': '💵',
        'description': 'Other income sources',
        'keywords': []
    },
}

def create_categories():
    """Create all categories"""
    print("Creating categories...")
    print("=" * 60)
    
    created_count = 0
    updated_count = 0
    
    for name, data in CATEGORIES.items():
        category, created = Category.objects.get_or_create(
            name=name,
            defaults={
                'is_expense': data['is_expense'],
                'icon': data['icon'],
                'description': data['description']
            }
        )
        
        if created:
            print(f"✓ Created: {data['icon']} {name}")
            created_count += 1
        else:
            # Update existing
            category.icon = data['icon']
            category.description = data['description']
            category.is_expense = data['is_expense']
            category.save()
            print(f"↻ Updated: {data['icon']} {name}")
            updated_count += 1
    
    print("=" * 60)
    print(f"Created: {created_count}, Updated: {updated_count}")
    print()
    return created_count + updated_count

def assign_categories_to_transactions():
    """Assign categories to transactions based on keywords"""
    print("Assigning categories to transactions...")
    print("=" * 60)
    
    # Get transactions without categories
    transactions = Transaction.objects.filter(category__isnull=True)
    total = transactions.count()
    
    if total == 0:
        print("No transactions without categories")
        return 0
    
    print(f"Found {total} transactions without categories")
    print()
    
    assigned_count = 0
    
    for transaction in transactions:
        description = transaction.description.lower()
        transaction_type = transaction.transaction_type.lower()
        
        # Try to match based on keywords
        matched_category = None
        
        for category_name, data in CATEGORIES.items():
            # Check if transaction type matches category type
            if data['is_expense'] and transaction_type not in ['expense', 'debit']:
                continue
            if not data['is_expense'] and transaction_type not in ['income', 'credit']:
                continue
            
            # Check keywords
            for keyword in data['keywords']:
                if keyword in description:
                    matched_category = category_name
                    break
            
            if matched_category:
                break
        
        # If no match, use default category
        if not matched_category:
            if transaction_type in ['expense', 'debit']:
                matched_category = 'General Expense'
            else:
                matched_category = 'Other Income'
        
        # Assign category
        category = Category.objects.get(name=matched_category)
        transaction.category = category
        transaction.save()
        
        assigned_count += 1
        if assigned_count % 10 == 0:
            print(f"  Processed {assigned_count}/{total}...")
    
    print("=" * 60)
    print(f"✓ Assigned categories to {assigned_count} transactions")
    print()
    return assigned_count

def show_category_stats():
    """Show statistics of categories"""
    print("Category Statistics")
    print("=" * 60)
    
    expense_categories = Category.objects.filter(is_expense=True).order_by('name')
    income_categories = Category.objects.filter(is_expense=False).order_by('name')
    
    print("\nExpense Categories:")
    print("-" * 60)
    for category in expense_categories:
        count = Transaction.objects.filter(category=category).count()
        print(f"  {category.icon} {category.name:25} {count:4} transactions")
    
    print("\nIncome Categories:")
    print("-" * 60)
    for category in income_categories:
        count = Transaction.objects.filter(category=category).count()
        print(f"  {category.icon} {category.name:25} {count:4} transactions")
    
    print("=" * 60)
    
    # Overall stats
    total_transactions = Transaction.objects.count()
    categorized = Transaction.objects.filter(category__isnull=False).count()
    uncategorized = total_transactions - categorized
    
    print(f"\nTotal Transactions: {total_transactions}")
    print(f"Categorized: {categorized}")
    print(f"Uncategorized: {uncategorized}")
    print()

if __name__ == '__main__':
    print("\n" + "=" * 60)
    print("CATEGORY SETUP")
    print("=" * 60)
    print()
    
    # Create categories
    create_categories()
    
    # Assign to transactions
    assign_categories_to_transactions()
    
    # Show stats
    show_category_stats()
    
    print("=" * 60)
    print("DONE!")
    print("=" * 60)
    print()
