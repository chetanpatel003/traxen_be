#!/usr/bin/env python
"""
Auto-approve all pending transactions
Converts pending transactions to actual transactions
"""
import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')
django.setup()

from sms_parser.models import PendingTransaction
from transaction.models import Transaction
from django.db import transaction as db_transaction

def auto_approve_all_pending():
    """Auto-approve all pending transactions"""
    
    # Get all pending transactions
    pending_txns = PendingTransaction.objects.filter(status='pending')
    
    print(f"Found {pending_txns.count()} pending transactions to approve")
    
    approved_count = 0
    failed_count = 0
    
    for pending_txn in pending_txns:
        try:
            with db_transaction.atomic():
                # Create actual transaction
                actual_transaction = Transaction.objects.create(
                    user=pending_txn.user,
                    amount=pending_txn.amount,
                    merchant=pending_txn.merchant,
                    category=pending_txn.category,
                    transaction_type=pending_txn.transaction_type,
                    date=pending_txn.date,
                    description=pending_txn.description or f"Auto-imported from SMS",
                    is_auto=True  # Mark as auto-imported
                )
                
                # Update pending transaction
                pending_txn.status = 'approved'
                pending_txn.approved_transaction = actual_transaction
                pending_txn.save()
                
                approved_count += 1
                
                if approved_count % 10 == 0:
                    print(f"Approved {approved_count} transactions...")
                    
        except Exception as e:
            print(f"Error approving transaction {pending_txn.id}: {e}")
            failed_count += 1
    
    print(f"\n✅ Auto-approval complete!")
    print(f"   Approved: {approved_count}")
    print(f"   Failed: {failed_count}")
    print(f"   Total: {pending_txns.count()}")
    
    # Show transaction counts
    total_transactions = Transaction.objects.count()
    print(f"\n📊 Total transactions in database: {total_transactions}")

if __name__ == '__main__':
    auto_approve_all_pending()
