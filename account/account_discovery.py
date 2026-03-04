"""
Intelligent Account Discovery and Assignment System
Auto-creates accounts from SMS data and learns from user corrections
"""

import logging
import re
from typing import Optional, Dict, List, Tuple
from decimal import Decimal
from django.contrib.auth.models import User
from django.db.models import Count, Q

from .models import Account, AccountType
from transaction.models import Transaction

logger = logging.getLogger(__name__)


class AccountDiscovery:
    """
    Discovers and creates accounts from SMS data
    Uses pattern matching + AI to assign transactions to correct accounts
    """
    
    # Bank name patterns
    BANK_PATTERNS = {
        'HDFC': ['HDFC', 'HDFCBK'],
        'SBI': ['SBI', 'SBIINB', 'SBIPSG'],
        'ICICI': ['ICICI', 'ICICIB'],
        'Axis': ['AXIS', 'AXISBK'],
        'Kotak': ['KOTAK', 'KOTAKBK'],
        'PNB': ['PNB', 'PNBSMS'],
        'BOI': ['BOI', 'BOISMS'],
        'Paytm': ['PAYTM', 'PAYTMB'],
        'GPay': ['GPAY', 'GOOGLEPAY'],
        'PhonePe': ['PHONEPE', 'PHONEP'],
        'Amazon Pay': ['AMAZNP', 'AMAZONPAY'],
    }
    
    def __init__(self, user: User):
        self.user = user
    
    def discover_accounts_from_sms_batch(self, sms_messages: List[Dict]) -> List[Account]:
        """
        Discover all unique accounts from a batch of SMS messages
        
        Args:
            sms_messages: List of dicts with 'sender' and 'message' keys
            
        Returns:
            List of created Account objects
        """
        discovered = {}  # key: (bank_name, account_hint) -> account_data
        
        for sms in sms_messages:
            sender = sms.get('sender', '')
            message = sms.get('message', '')
            
            # Extract account info
            bank_name = self._identify_bank(sender)
            account_hint = self._extract_account_number(message)
            
            if bank_name and account_hint:
                key = (bank_name, account_hint)
                if key not in discovered:
                    # Determine account type from SMS patterns
                    account_type = self._guess_account_type(message, sender)
                    
                    discovered[key] = {
                        'bank_name': bank_name,
                        'account_hint': account_hint,
                        'account_type': account_type,
                        'sms_count': 1
                    }
                else:
                    discovered[key]['sms_count'] += 1
        
        # Create accounts
        created_accounts = []
        for (bank_name, account_hint), data in discovered.items():
            account = self._create_or_get_account(
                bank_name=bank_name,
                account_hint=account_hint,
                account_type=data['account_type'],
                sms_count=data['sms_count']
            )
            if account:
                created_accounts.append(account)
                logger.info(f"Discovered account: {account.name} (*{account_hint})")
        
        return created_accounts
    
    def _identify_bank(self, sender: str) -> Optional[str]:
        """Identify bank name from SMS sender"""
        sender_upper = sender.upper()
        
        for bank_name, patterns in self.BANK_PATTERNS.items():
            for pattern in patterns:
                if pattern in sender_upper:
                    return bank_name
        
        # Try to extract bank name from sender
        # e.g., "HDFCBK" -> "HDFC Bank"
        if len(sender) >= 3:
            return sender[:6].title()
        
        return None
    
    def _extract_account_number(self, message: str) -> Optional[str]:
        """Extract last 4 digits of account number from SMS"""
        patterns = [
            r'a\/c\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'account\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'card\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'\*+(\d{4})',  # *1234
            r'XX(\d{4})',   # XX1234
        ]
        
        for pattern in patterns:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                digits = match.group(1)
                # Return last 4 digits
                return digits[-4:] if len(digits) >= 4 else digits
        
        return None
    
    def _guess_account_type(self, message: str, sender: str) -> str:
        """Guess account type from SMS content"""
        message_lower = message.lower()
        sender_lower = sender.lower()
        
        # Credit card indicators
        if any(word in message_lower for word in ['card', 'credit card', 'cc']):
            return 'credit'
        
        # Wallet/UPI indicators
        if any(word in sender_lower for word in ['paytm', 'gpay', 'phonepe', 'amazon']):
            return 'wallet'
        
        # Savings account indicators
        if any(word in message_lower for word in ['savings', 'saving', 'sav a/c']):
            return 'savings'
        
        # Default to checking
        return 'checking'
    
    def _create_or_get_account(self, bank_name: str, account_hint: str, 
                               account_type: str, sms_count: int) -> Optional[Account]:
        """Create account if it doesn't exist"""
        # Create account name
        account_name = f"{bank_name} *{account_hint}"
        
        # Check if account already exists by exact name
        existing = Account.objects.filter(
            user=self.user,
            name=account_name
        ).first()
        
        if existing:
            logger.info(f"Account already exists: {account_name}")
            return existing
        
        # Get or create account type
        type_obj, _ = AccountType.objects.get_or_create(
            name=account_type.title(),
            defaults={
                'description': f'{account_type.title()} account',
                'icon': self._get_account_type_icon(account_type)
            }
        )
        
        # Use get_or_create to avoid duplicates
        account, created = Account.objects.get_or_create(
            user=self.user,
            name=account_name,
            defaults={
                'type': type_obj,
                'current_balance': Decimal('0.00'),
                'description': f"Auto-discovered from {sms_count} SMS messages",
                'is_active': True
            }
        )
        
        if created:
            logger.info(f"Created new account: {account_name}")
        
        return account
    
    def _get_account_type_icon(self, account_type: str) -> str:
        """Get icon for account type"""
        icons = {
            'checking': '🏦',
            'savings': '💰',
            'credit': '💳',
            'wallet': '👛',
            'investment': '📈',
        }
        return icons.get(account_type, '🏦')
    
    def assign_account_intelligently(self, transaction_data: Dict) -> Optional[Account]:
        """
        Intelligently assign account to transaction
        Uses pattern matching + learning from past assignments
        
        Args:
            transaction_data: Dict with 'sender', 'message', 'account_hint'
            
        Returns:
            Best matching Account or None
        """
        sender = transaction_data.get('sender', '')
        message = transaction_data.get('message', '')
        account_hint = transaction_data.get('account_hint', '')
        
        # Get all user's accounts
        accounts = Account.objects.filter(user=self.user, is_active=True)
        
        if not accounts.exists():
            return None
        
        # Strategy 1: Exact match on account hint
        if account_hint:
            exact_match = accounts.filter(
                Q(description__icontains=account_hint) |
                Q(name__icontains=account_hint)
            ).first()
            if exact_match:
                logger.info(f"Exact match: {exact_match.name}")
                return exact_match
        
        # Strategy 2: Match by bank name
        bank_name = self._identify_bank(sender)
        if bank_name:
            bank_match = accounts.filter(name__icontains=bank_name).first()
            if bank_match:
                logger.info(f"Bank match: {bank_match.name}")
                return bank_match
        
        # Strategy 3: Learn from past assignments
        # Find similar transactions and see which account was used
        if account_hint:
            similar_transactions = Transaction.objects.filter(
                user=self.user,
                description__icontains=account_hint
            ).exclude(account__isnull=True)
            
            if similar_transactions.exists():
                # Get most frequently used account for this pattern
                account_usage = similar_transactions.values('account').annotate(
                    count=Count('account')
                ).order_by('-count').first()
                
                if account_usage:
                    learned_account = Account.objects.get(id=account_usage['account'])
                    logger.info(f"Learned match: {learned_account.name}")
                    return learned_account
        
        # Strategy 4: Return None to trigger account creation
        # Don't default to first account - let the system create a new one
        logger.info(f"No match found - will create new account")
        return None


class AccountLearningSystem:
    """
    Learns from user corrections to improve future account assignments
    """
    
    @staticmethod
    def record_user_correction(transaction: Transaction, old_account: Account, 
                              new_account: Account):
        """
        Record when user changes account assignment
        This data is used to improve future predictions
        """
        # Extract pattern from transaction
        pattern = AccountLearningSystem._extract_pattern(transaction)
        
        if pattern:
            # Store in cache for quick lookup
            from django.core.cache import cache
            cache_key = f"account_pattern:{transaction.user_id}:{pattern}"
            cache.set(cache_key, new_account.id, timeout=86400 * 30)  # 30 days
            
            logger.info(f"Learned: {pattern} -> {new_account.name}")
    
    @staticmethod
    def _extract_pattern(transaction: Transaction) -> Optional[str]:
        """Extract pattern from transaction for learning"""
        # Use account hint from description
        desc = transaction.description.lower()
        
        # Look for account number pattern
        match = re.search(r'\*+(\d{4})', desc)
        if match:
            return f"account_{match.group(1)}"
        
        # Look for bank name
        for bank_name in ['hdfc', 'sbi', 'icici', 'axis', 'kotak']:
            if bank_name in desc:
                return f"bank_{bank_name}"
        
        return None
    
    @staticmethod
    def get_learned_account(user: User, pattern: str) -> Optional[Account]:
        """Get learned account for a pattern"""
        from django.core.cache import cache
        cache_key = f"account_pattern:{user.id}:{pattern}"
        account_id = cache.get(cache_key)
        
        if account_id:
            try:
                return Account.objects.get(id=account_id, user=user, is_active=True)
            except Account.DoesNotExist:
                pass
        
        return None


def auto_discover_and_assign_accounts(user: User, sms_batch: List[Dict]) -> Dict:
    """
    Main function to auto-discover accounts and assign transactions
    
    Args:
        user: User object
        sms_batch: List of SMS dicts with 'sender' and 'message'
        
    Returns:
        Dict with discovery results
    """
    discovery = AccountDiscovery(user)
    
    # Discover accounts
    discovered_accounts = discovery.discover_accounts_from_sms_batch(sms_batch)
    
    # Assign existing unassigned transactions
    unassigned = Transaction.objects.filter(
        user=user,
        account__isnull=True
    )
    
    assigned_count = 0
    for transaction in unassigned:
        account = discovery.assign_account_intelligently({
            'sender': '',  # Not available in transaction
            'message': transaction.description,
            'account_hint': ''  # Extract from description if needed
        })
        
        if account:
            transaction.account = account
            transaction.save()
            assigned_count += 1
    
    return {
        'discovered_accounts': len(discovered_accounts),
        'assigned_transactions': assigned_count,
        'accounts': [acc.name for acc in discovered_accounts]
    }
