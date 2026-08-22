import re
from django.db import IntegrityError, transaction as db_transaction
from django.utils import timezone
from decimal import Decimal
from typing import Optional, Dict, Any
import hashlib

from transaction.models import Transaction, Category, Merchant, MerchantCategoryMap, MerchantAlias
from account.models import Account
from account.account_discovery import AccountDiscovery, AccountLearningSystem
from .models import SMSMessage
from .merchant_cleaner import get_merchant_cleaner


# A credit that is really money coming back for a prior purchase. Flagged so analytics
# nets it against expense and never counts it as income (Master Spec §10).
REFUND_PATTERN = re.compile(r'\b(refund(?:ed)?|reversal|reversed|charge\s?back)\b', re.IGNORECASE)


def is_refund_sms(text: str) -> bool:
    """True if the SMS text indicates a refund/reversal."""
    return bool(text and REFUND_PATTERN.search(text))


# Signals that a charge is a recurring subscription. Two kinds:
#  1. Auto-debit / mandate language common in Indian bank SMS.
#  2. Well-known subscription merchants.
# When either matches we set Transaction.is_recurring so the analytics behavior
# engine can flag it as a subscription from the very first charge (instead of
# waiting for 3 monthly repeats to be inferred).
RECURRING_KEYWORDS = re.compile(
    r'\b(e[-\s]?mandate|mandate|standing\s*instruction|auto[-\s]?debit(?:ed)?|auto[-\s]?pay|autopay'
    r'|nach|ecs|si\s*debit|recurring|subscription|renew(?:ed|al)?)\b',
    re.IGNORECASE,
)
SUBSCRIPTION_MERCHANTS = re.compile(
    r'\b(netflix|spotify|hotstar|disney\+?|prime\s*video|amazon\s*prime|youtube\s*premium|jiocinema|jiohotstar'
    r'|sonyliv|zee5|gaana|wynk|apple\s*(?:music|tv|icloud|one)|google\s*one|audible|linkedin\s*premium|canva'
    r'|chatgpt|openai|adobe|dropbox|notion|microsoft\s*365|office\s*365|xbox|playstation|swiggy\s*one'
    r'|zomato\s*(?:gold|pro)|cult\.?fit|gym)\b',
    re.IGNORECASE,
)


def is_recurring_sms(text: str) -> bool:
    """True if the SMS text indicates a recurring subscription / auto-debit."""
    return bool(text and (RECURRING_KEYWORDS.search(text) or SUBSCRIPTION_MERCHANTS.search(text)))


def clean_merchant_name(merchant_text: str) -> str:
    """
    Clean merchant name to remove clutter and format properly.
    Now uses the EnhancedMerchantCleaner for better results.
    
    Args:
        merchant_text: Raw merchant name from SMS
        
    Returns:
        Clean, properly formatted merchant name
    """
    if not merchant_text:
        return "Unknown"
    
    # Use the enhanced merchant cleaner
    cleaner = get_merchant_cleaner()
    return cleaner.clean_merchant_name(merchant_text)


def find_account_by_hint(user, account_hint: str, sender: str, message: str = '') -> Optional[Account]:
    """
    Find user's account based on hints from SMS using intelligent discovery
    Creates account if it doesn't exist
    """
    # Use intelligent account discovery
    discovery = AccountDiscovery(user)
    
    # First try to assign to existing account
    account = discovery.assign_account_intelligently({
        'sender': sender,
        'message': message,
        'account_hint': account_hint
    })
    
    # If no account found, discover and create from this SMS
    if not account:
        discovered = discovery.discover_accounts_from_sms_batch([{
            'sender': sender,
            'message': message
        }])
        
        if discovered:
            account = discovered[0]
            print(f"Auto-created account: {account.name}")
    
    return account


# Keyword -> (canonical category name, icon). First match wins. Shared source of
# truth for keyword categorization from merchant/description text.
CATEGORY_KEYWORDS = [
    # ORDER MATTERS — first match wins, so the most specific categories come first.
    # Keywords are matched on WORD BOUNDARIES (see _compiled_keywords), never as bare
    # substrings: "Coca Cola" must not become Transportation because it contains "ola".
    (['rent', 'landlord', 'lease', 'brokerage', 'maintenance charges', 'society charges'],
     'Rent', '🏠'),
    (['emi', 'loan', 'instalment', 'installment', 'mortgage', 'credit card bill',
      'home loan', 'car loan', 'personal loan'], 'EMI', '💳'),
    (['insurance', 'lic', 'mediclaim', 'policy premium', 'term plan'], 'Insurance', '🛡️'),
    # Groceries before Food & Dining (a supermarket run is not eating out).
    (['grocery', 'groceries', 'supermarket', 'bigbasket', 'blinkit', 'zepto', 'dmart',
      'jiomart', 'grofers', 'instamart', 'kirana', 'provisions', 'vegetables', 'sabzi',
      'fruits', 'milk', 'reliance fresh', 'more supermarket', 'nature basket',
      'spencers', 'star bazaar'], 'Groceries', '🛒'),
    (['swiggy', 'zomato', 'restaurant', 'cafe', 'coffee', 'food', 'dominos', 'pizza',
      'mcdonalds', 'kfc', 'subway', 'burger', 'starbucks', 'dhaba', 'bakery', 'biryani',
      'dinner', 'lunch', 'breakfast', 'brunch', 'snacks', 'eating out', 'takeaway',
      'zepto cafe'], 'Food & Dining', '🍽️'),
    # Travel before Transportation: a flight/hotel is a trip, not a daily commute.
    (['flight', 'airline', 'indigo', 'vistara', 'spicejet', 'airbnb', 'oyo',
      'makemytrip', 'goibibo', 'yatra', 'irctc', 'holiday', 'vacation', 'trip',
      'visa fee', 'passport'], 'Travel', '✈️'),
    (['uber', 'ola', 'rapido', 'fuel', 'petrol', 'diesel', 'metro', 'bus', 'taxi',
      'cab', 'auto', 'fastag', 'toll', 'parking', 'train ticket'], 'Transportation', '🚗'),
    (['electricity', 'water bill', 'gas cylinder', 'lpg', 'indane', 'internet',
      'broadband', 'wifi', 'recharge', 'bill payment', 'utility', 'airtel', 'jio',
      'vodafone', 'bsnl', 'dth', 'tata power', 'adani electricity'], 'Bills & Utilities', '💡'),
    (['hospital', 'clinic', 'doctor', 'dentist', 'pharmacy', 'chemist', 'medicine',
      'medical', 'mediplus', 'netmeds', 'pharmeasy', 'apollo', 'diagnostics',
      'lab test', 'gym', 'fitness', 'yoga'], 'Healthcare', '🏥'),
    (['school', 'college', 'tuition', 'coaching', 'course', 'udemy', 'coursera',
      'education', 'exam fee', 'books', 'stationery'], 'Education', '📚'),
    (['netflix', 'hotstar', 'spotify', 'prime video', 'movie', 'cinema', 'theatre',
      'gaming', 'entertainment', 'bookmyshow', 'pvr', 'inox', 'concert'],
     'Entertainment', '🎬'),
    (['amazon', 'flipkart', 'myntra', 'ajio', 'shopping', 'mall', 'clothes', 'shoes',
      'nykaa', 'meesho', 'electronics'], 'Shopping', '🛍️'),
    (['groww', 'zerodha', 'upstox', 'mutual fund', 'sip', 'stocks', 'investment',
      'trading', 'nps', 'ppf'], 'Investment', '📈'),
]

# One compiled word-boundary regex per category, built once.
_COMPILED_KEYWORDS = None


def _compiled_keywords():
    """Compile the keyword table into word-boundary regexes.

    Substring matching produced silent mis-categorisation ("Coca Cola" and
    "chocolate" -> Transportation via "ola"; "Bill Gates" -> Bills; "gossip" ->
    Investment via "sip"). Anchoring on \\b fixes that while still supporting
    multi-word phrases like "reliance fresh".
    """
    global _COMPILED_KEYWORDS
    if _COMPILED_KEYWORDS is None:
        _COMPILED_KEYWORDS = [
            (re.compile(r'\b(?:%s)\b' % '|'.join(re.escape(w) for w in words), re.I), name, icon)
            for words, name, icon in CATEGORY_KEYWORDS
        ]
    return _COMPILED_KEYWORDS


def global_category(name: str, icon: str = '', description: str = '') -> Category:
    """Fetch (or create) a GLOBAL category by name.

    Plain get_or_create(name=...) ignores the ``user`` column, so it can bind to some
    other user's PRIVATE category of the same name — that user's category isn't
    visible to anyone else, so the transaction would look uncategorised to its owner.
    Auto-categorisation must always resolve to the shared (user=None) taxonomy.
    """
    cat = Category.objects.filter(name__iexact=name, is_expense=True, user__isnull=True).first()
    if cat is None:
        cat = Category.objects.create(
            name=name, is_expense=True, user=None, icon=icon, description=description
        )
    return cat


def categorize_from_text(text: str, is_expense: bool = True) -> Optional[Category]:
    """
    Derive a Category from free text (a description and/or merchant) via keyword
    matching. Returns None when nothing matches, so the caller keeps the existing
    category. Unlike get_or_create_category(), this creates NO MerchantCategoryMap
    rows, so it is safe to run on arbitrary user-typed descriptions.
    """
    if not text:
        return None
    for pattern, name, icon in _compiled_keywords():
        if pattern.search(text):
            return global_category(name, icon)
    return None


def get_or_create_category(transaction_type: str, merchant: str = None, category_name: str = None, user=None) -> Category:
    """
    Get or create appropriate category based on transaction details.
    Uses MerchantCategoryMap for intelligent category selection.
    
    Priority:
    1. User-specific merchant mapping
    2. Global merchant mapping
    3. Keyword-based categorization
    4. Default category
    """
    is_expense = (transaction_type == 'expense')
    
    # First, try to get category from MerchantCategoryMap
    if merchant:
        mapped_category = MerchantCategoryMap.get_category_for_merchant(merchant, user)
        if mapped_category:
            return mapped_category
    
    # Use provided category name if available
    if category_name:
        # Try exact match (case-insensitive)
        category = Category.objects.filter(
            name__iexact=category_name
        ).first()
        
        if category:
            # Create mapping for future use
            if merchant:
                MerchantCategoryMap.update_or_create_mapping(
                    merchant, category, user=None, is_user_defined=False
                )
            return category
        
        # Try partial match
        category = Category.objects.filter(
            name__icontains=category_name
        ).first()
        
        if category:
            if merchant:
                MerchantCategoryMap.update_or_create_mapping(
                    merchant, category, user=None, is_user_defined=False
                )
            return category
        
        # Try reverse match (category name contains parsed name)
        for cat in Category.objects.all():
            if category_name.lower() in cat.name.lower() or cat.name.lower() in category_name.lower():
                if merchant:
                    MerchantCategoryMap.update_or_create_mapping(
                        merchant, cat, user=None, is_user_defined=False
                    )
                return cat
    
    # Try to categorize based on merchant/description using keywords
    if merchant:
        merchant_lower = merchant.lower()
        category = None
        
        # Groceries — checked BEFORE Food & Dining (supermarkets are not eating out)
        if any(word in merchant_lower for word in ['grocery', 'groceries', 'supermarket', 'bigbasket',
                                                   'blinkit', 'zepto', 'dmart', 'jiomart', 'kirana',
                                                   'reliance fresh', 'more supermarket', 'spencer']):
            category = Category.objects.get_or_create(
                name='Groceries',
                is_expense=True,
                defaults={'description': 'Supermarkets, kirana, daily provisions', 'icon': '🛒'}
            )[0]

        # Food & Dining
        elif any(word in merchant_lower for word in ['swiggy', 'zomato', 'restaurant', 'cafe', 'food', 'dominos', 'pizza', 'mcdonald', 'kfc', 'subway']):
            category = Category.objects.get_or_create(
                name='Food & Dining',
                is_expense=True,
                defaults={'description': 'Restaurants, cafes, food delivery', 'icon': '🍽️'}
            )[0]
        
        # Transportation
        elif any(word in merchant_lower for word in ['uber', 'ola', 'rapido', 'fuel', 'petrol', 'diesel', 'metro', 'bus', 'taxi']):
            category = Category.objects.get_or_create(
                name='Transportation',
                is_expense=True,
                defaults={'description': 'Fuel, taxi, public transport', 'icon': '🚗'}
            )[0]
        
        # Shopping
        elif any(word in merchant_lower for word in ['amazon', 'flipkart', 'myntra', 'ajio', 'shopping', 'mall', 'store']):
            category = Category.objects.get_or_create(
                name='Shopping',
                is_expense=True,
                defaults={'description': 'Clothing, electronics, online shopping', 'icon': '🛍️'}
            )[0]
        
        # Bills & Utilities
        elif any(word in merchant_lower for word in ['electricity', 'water', 'gas', 'internet', 'broadband', 'mobile', 'recharge', 'bill', 'utility']):
            category = Category.objects.get_or_create(
                name='Bills & Utilities',
                is_expense=True,
                defaults={'description': 'Electricity, water, internet, phone bills', 'icon': '💡'}
            )[0]
        
        # Entertainment
        elif any(word in merchant_lower for word in ['netflix', 'prime', 'hotstar', 'spotify', 'movie', 'cinema', 'theatre', 'game']):
            category = Category.objects.get_or_create(
                name='Entertainment',
                is_expense=True,
                defaults={'description': 'Movies, streaming, games, events', 'icon': '🎬'}
            )[0]
        
        # Healthcare
        elif any(word in merchant_lower for word in ['hospital', 'clinic', 'doctor', 'pharmacy', 'medicine', 'medical', 'health']):
            category = Category.objects.get_or_create(
                name='Healthcare',
                is_expense=True,
                defaults={'description': 'Medical, pharmacy, insurance', 'icon': '🏥'}
            )[0]
        
        # Investment
        elif any(word in merchant_lower for word in ['groww', 'zerodha', 'upstox', 'mutual', 'sip', 'stock', 'investment', 'trading']):
            category = Category.objects.get_or_create(
                name='Investment',
                is_expense=True,
                defaults={'description': 'Stocks, mutual funds, SIP', 'icon': '📈'}
            )[0]
        
        # If category found via keywords, create mapping for future
        if category:
            MerchantCategoryMap.update_or_create_mapping(
                merchant, category, user=None, is_user_defined=False
            )
            return category
    
    # Default categories
    if is_expense:
        default_name = 'General Expense'
        icon = '💰'
    else:
        default_name = 'Other Income'
        icon = '💵'
    
    # Get or create default category
    category = Category.objects.get_or_create(
        name=default_name,
        is_expense=is_expense,
        defaults={
            'description': f'Auto-created category for {transaction_type}',
            'icon': icon
        }
    )[0]
    
    return category


def generate_sms_hash(sender: str, body: str, received_at, amount: Decimal) -> str:
    """
    Stable dedup key for an SMS-derived transaction: sender + body + amount.

    ``received_at`` is accepted for call-compatibility but deliberately NOT hashed.
    The same SMS can be delivered by two capture paths (the background broadcast
    receiver and the in-app inbox sync) whose timestamps differ by a second or two;
    including it produced different hashes for the same message and created duplicate
    transactions. Bank SMS carry unique reference numbers, so sender+body+amount
    identifies the event.
    """
    unique_string = f"{sender}|{body}|{amount}"
    return hashlib.sha256(unique_string.encode('utf-8')).hexdigest()


def find_or_create_merchant_with_alias(raw_name: str, category=None) -> Optional[Merchant]:
    """
    Find or create a merchant, using alias matching for better normalization.
    
    This function:
    1. Cleans the merchant name using EnhancedMerchantCleaner
    2. Checks if an alias exists for this name
    3. If alias found, returns the canonical merchant
    4. If not found, checks for similar existing merchants (fuzzy matching)
    5. Creates new merchant if no match found
    6. Automatically creates aliases for variations
    
    Args:
        raw_name: Raw merchant name from SMS
        category: Optional category to associate with merchant
        
    Returns:
        Merchant object or None
    """
    if not raw_name:
        return None
    
    # Clean the merchant name
    cleaner = get_merchant_cleaner()
    cleaned_name = cleaner.clean_merchant_name(raw_name)
    
    if not cleaned_name or cleaned_name == "Unknown":
        return None
    
    # Step 1: Check if an alias exists for this cleaned name
    canonical_merchant = MerchantAlias.find_canonical_merchant(cleaned_name)
    if canonical_merchant:
        # Update transaction count
        canonical_merchant.transaction_count += 1
        canonical_merchant.save(update_fields=['transaction_count', 'updated_at'])
        return canonical_merchant
    
    # Step 2: Try to find exact match by normalized name
    normalized = Merchant.normalize_name(cleaned_name)
    merchant = Merchant.objects.filter(name=normalized).first()
    
    if merchant:
        merchant.transaction_count += 1
        merchant.save(update_fields=['transaction_count', 'updated_at'])
        return merchant
    
    # Step 3: Try fuzzy matching with existing merchants
    # Get all existing merchant display names
    existing_merchants = Merchant.objects.all()
    if existing_merchants.exists():
        existing_names = [m.display_name for m in existing_merchants]
        similar_matches = cleaner.find_similar_names(cleaned_name, existing_names, threshold=0.85)
        
        if similar_matches:
            # Found a similar merchant - use it and create an alias
            similar_name, similarity = similar_matches[0]
            canonical_merchant = Merchant.objects.filter(display_name=similar_name).first()
            
            if canonical_merchant:
                # Create an alias for this variation
                MerchantAlias.create_alias(
                    alias_name=cleaned_name,
                    canonical_merchant=canonical_merchant,
                    confidence=similarity,
                    user_confirmed=False
                )
                
                canonical_merchant.transaction_count += 1
                canonical_merchant.save(update_fields=['transaction_count', 'updated_at'])
                return canonical_merchant
    
    # Step 4: No match found - create new merchant
    merchant = Merchant.objects.create(
        name=normalized,
        display_name=cleaned_name,
        category=category,
        transaction_count=1
    )
    
    # Create a self-referencing alias for future lookups
    MerchantAlias.create_alias(
        alias_name=cleaned_name,
        canonical_merchant=merchant,
        confidence=1.0,
        user_confirmed=False
    )
    
    return merchant


def create_transaction_from_sms(
    user,
    sms: SMSMessage,
    parsed_data: Dict[str, Any]
) -> Optional[Transaction]:
    """
    Create a transaction from parsed SMS data
    Returns None if transaction already exists (duplicate)
    """
    # Generate unique hash for this SMS
    sms_hash = generate_sms_hash(
        sms.sender,
        sms.message_body,
        sms.received_at,
        parsed_data['amount']
    )
    
    # Check if THIS USER already has a transaction with this hash (per-user dedup —
    # different users legitimately have the same bank SMS content).
    existing = Transaction.objects.filter(user=user, sms_hash=sms_hash).first()
    if existing:
        print(f"Duplicate transaction detected for user {user.id} (hash: {sms_hash[:16]}...), skipping")
        return None
    
    # Find appropriate account using intelligent discovery
    account = find_account_by_hint(
        user,
        parsed_data.get('account_hint'),
        sms.sender,
        sms.message_body
    )
    
    if not account:
        # Fallback: use first active account or create a default one
        account = Account.objects.filter(user=user, is_active=True).first()
        if not account:
            account = Account.objects.create(
                user=user,
                name='Bank Account',
                current_balance=Decimal('0.00'),
                is_active=True,
            )
    
    # Get or create category using parsed category name and MerchantCategoryMap
    category = get_or_create_category(
        parsed_data['type'],
        parsed_data.get('merchant'),
        parsed_data.get('category'),  # Use category from parser
        user  # Pass user for user-specific mappings
    )
    
    # Get or create Merchant object using enhanced alias matching
    merchant_obj = None
    merchant_raw = parsed_data.get('merchant') or ''
    if merchant_raw:
        merchant_obj = find_or_create_merchant_with_alias(merchant_raw, category)
    
    # Build clean description - just show cleaned merchant name or simple description
    if merchant_obj:
        description = merchant_obj.display_name
    elif parsed_data.get('upi_id'):
        # For UPI transactions, show the UPI ID without the prefix
        upi_id = parsed_data['upi_id']
        if '@' in upi_id:
            description = upi_id.split('@')[0]  # Show just the username part
        else:
            description = upi_id
    else:
        # Fallback to a simple description based on transaction type
        if parsed_data['type'] == 'expense':
            description = "Expense"
        else:
            description = "Income"
    
    # Create transaction with unique hash.
    #
    # The filter() check above is only a fast path: two captures of the same SMS can be
    # processed concurrently, both see "no existing row", and both insert. The
    # uniq_user_sms_hash DB constraint is what actually settles the race — the loser gets
    # an IntegrityError here and bails out BEFORE touching the balance or notifying, so a
    # duplicate delivery can neither double-count the money nor double-notify.
    # Scoped in atomic() so the failed INSERT doesn't poison an outer transaction.
    try:
        with db_transaction.atomic():
            transaction = Transaction.objects.create(
                user=user,
                account=account,
                category=category,
                merchant=merchant_obj,
                merchant_raw=merchant_raw,
                transaction_type=parsed_data['type'],
                amount=parsed_data['amount'],
                description=description,
                date=sms.received_at,
                is_auto=True,
                is_refund=is_refund_sms(sms.message_body),
                is_recurring=is_recurring_sms(sms.message_body),
                sms_hash=sms_hash  # Store the unique hash
            )
    except IntegrityError:
        print(f"Duplicate transaction race lost for user {user.id} (hash: {sms_hash[:16]}...), skipping")
        return None

    # Update account balance
    if parsed_data['type'] == 'expense':
        account.current_balance -= Decimal(str(parsed_data['amount']))
    else:
        account.current_balance += Decimal(str(parsed_data['amount']))
    account.save()

    # Fire a push notification (best-effort; never breaks transaction creation).
    try:
        from notifications.services import notify_transaction_created
        notify_transaction_created(user, transaction)
    except Exception:
        pass

    return transaction
