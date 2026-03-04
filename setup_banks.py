"""
Script to populate common Indian banks in the database
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from account.models import Bank

# Common Indian banks
BANKS = [
    {'name': 'State Bank of India', 'code': 'SBI'},
    {'name': 'HDFC Bank', 'code': 'HDFC'},
    {'name': 'ICICI Bank', 'code': 'ICICI'},
    {'name': 'Axis Bank', 'code': 'AXIS'},
    {'name': 'Kotak Mahindra Bank', 'code': 'KOTAK'},
    {'name': 'Punjab National Bank', 'code': 'PNB'},
    {'name': 'Bank of Baroda', 'code': 'BOB'},
    {'name': 'Canara Bank', 'code': 'CANARA'},
    {'name': 'Union Bank of India', 'code': 'UNION'},
    {'name': 'Bank of India', 'code': 'BOI'},
    {'name': 'Indian Bank', 'code': 'INDIAN'},
    {'name': 'Central Bank of India', 'code': 'CENTRAL'},
    {'name': 'IDBI Bank', 'code': 'IDBI'},
    {'name': 'IndusInd Bank', 'code': 'INDUSIND'},
    {'name': 'Yes Bank', 'code': 'YES'},
    {'name': 'Federal Bank', 'code': 'FEDERAL'},
    {'name': 'IDFC First Bank', 'code': 'IDFC'},
    {'name': 'RBL Bank', 'code': 'RBL'},
    {'name': 'South Indian Bank', 'code': 'SIB'},
    {'name': 'Karur Vysya Bank', 'code': 'KVB'},
]

def setup_banks():
    """Create banks in the database"""
    created_count = 0
    updated_count = 0
    
    for bank_data in BANKS:
        bank, created = Bank.objects.get_or_create(
            name=bank_data['name'],
            defaults={'code': bank_data['code'], 'is_active': True}
        )
        
        if created:
            created_count += 1
            print(f"✓ Created: {bank.name}")
        else:
            updated_count += 1
            print(f"- Already exists: {bank.name}")
    
    print(f"\n✅ Setup complete!")
    print(f"   Created: {created_count} banks")
    print(f"   Existing: {updated_count} banks")
    print(f"   Total: {Bank.objects.count()} banks in database")

if __name__ == '__main__':
    setup_banks()
