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
    # "kiraya" means BOTH rent and fare, so a fare paired with a vehicle is matched
    # before Rent gets a chance at the bare word.
    (['auto kiraya', 'rickshaw kiraya', 'riksha kiraya', 'bus kiraya', 'taxi kiraya',
      'cab kiraya', 'gaadi kiraya', 'train kiraya', 'bus ka kiraya', 'auto ka kiraya',
      'ऑटो किराया', 'बस किराया'], 'Transportation', '🚗'),
    # Rent first — for a bachelor in a tier-2/3 city, PG/hostel rent is the anchor
    # expense, and "kiraya" is far more likely than "rent".
    (['rent', 'landlord', 'lease', 'brokerage', 'maintenance charges', 'society charges',
      'kiraya', 'kiraaya', 'kirya', 'makan kiraya', 'ghar ka kiraya', 'room rent',
      'flat rent', 'pg rent', 'pg', 'paying guest', 'hostel', 'mess and pg',
      'किराया', 'मकान', 'घर का किराया'],
     'Rent', '🏠'),
    (['emi', 'loan', 'instalment', 'installment', 'mortgage', 'credit card bill',
      'home loan', 'car loan', 'personal loan'], 'EMI', '💳'),
    (['insurance', 'lic', 'mediclaim', 'policy premium', 'term plan'], 'Insurance', '🛡️'),
    # A COOKED DISH outranks its raw ingredients — checked BEFORE Groceries so
    # "paratha aaloo" is a meal, not a potato purchase. Staple words (aloo, doodh,
    # atta) live in Groceries below; only prepared dishes belong here.
    (['paratha', 'parantha', 'parotha', 'roti', 'chapati', 'chapathi', 'naan',
      'kulcha', 'bhature', 'chole', 'chhole', 'rajma', 'kadhi', 'biryani', 'pulao',
      'pulav', 'dosa', 'idli', 'vada', 'samosa', 'kachori', 'poha', 'upma',
      'pakora', 'pakoda', 'bhaji', 'pav bhaji', 'misal', 'momos', 'chowmein',
      'chaumin', 'manchurian', 'thali', 'khana', 'khaana', 'nashta', 'nasta',
      'naashta', 'mess', 'mess bill', 'tiffin', 'canteen', 'dhaba', 'nukkad',
      'tapri', 'chaiwala', 'chai wala', 'khana peena', 'halwa', 'mithai', 'laddu',
      'ladoo', 'jalebi', 'rasgulla', 'gulab jamun', 'barfi', 'kulfi', 'lassi',
      'chaas', 'sharbat', 'thandai', 'nimbu pani', 'chaat', 'pani puri', 'pav',
      'vada pav', 'shawarma',
      'पराठा', 'रोटी', 'खाना', 'नाश्ता', 'मिठाई', 'बिरयानी', 'समोसा',
      'छोले', 'राजमा', 'लस्सी'], 'Food & Dining', '🍽️'),
    # Groceries before Food & Dining (a supermarket run is not eating out).
    # Staples you BUY are groceries; prepared dishes you EAT are Food & Dining.
    (['grocery', 'groceries', 'supermarket', 'bigbasket', 'blinkit', 'zepto', 'dmart',
      'jiomart', 'grofers', 'instamart', 'kirana', 'provisions', 'vegetables', 'sabzi',
      'fruits', 'milk', 'reliance fresh', 'more supermarket', 'nature basket',
      'spencers', 'star bazaar',
      'bread', 'eggs', 'rice', 'atta', 'flour', 'dal', 'pulses', 'sugar', 'salt',
      'cooking oil', 'ghee', 'butter', 'curd', 'paneer', 'cheese', 'chips', 'biscuit',
      'biscuits', 'namkeen', 'cereal', 'oats', 'maggi', 'noodles', 'spices', 'masala',
      'onion', 'potato', 'tomato', 'chocolate', 'detergent', 'shampoo', 'soap', 'toothpaste',
      'household', 'toiletries',
      # Hinglish staples. Spellings vary wildly by person, so common transliterations
      # are listed side by side (aloo/aaloo/alu, sabzi/sabji/subzi).
      'aloo', 'aaloo', 'alu', 'pyaz', 'pyaaz', 'pyas', 'tamatar', 'timatar',
      'sabzi', 'sabji', 'subzi', 'subji', 'sabzi mandi',
      'doodh', 'dudh', 'anda', 'ande', 'anday', 'chawal', 'chaawal',
      'daal', 'aata', 'maida', 'suji', 'sooji', 'besan', 'poha',
      'cheeni', 'chini', 'namak', 'haldi', 'mirch', 'jeera', 'dhaniya',
      'adrak', 'lehsun', 'nimbu', 'kela', 'seb', 'phal', 'fal',
      'dahi', 'makhan', 'rashan', 'ration', 'kirana store', 'kiryana',
      'सब्जी', 'दूध', 'आलू', 'प्याज', 'चावल', 'आटा', 'दाल', 'चीनी', 'नमक',
      'अंडा', 'पनीर', 'दही', 'राशन', 'किराना'], 'Groceries', '🛒'),
    (['swiggy', 'zomato', 'restaurant', 'cafe', 'coffee', 'food', 'dominos', 'pizza',
      'mcdonalds', 'kfc', 'subway', 'burger', 'starbucks', 'dhaba', 'bakery', 'biryani',
      'dinner', 'lunch', 'breakfast', 'brunch', 'snacks', 'eating out', 'takeaway',
      'zepto cafe',
      'pav', 'vada pav', 'samosa', 'dosa', 'idli', 'chaat', 'pani puri', 'momos',
      'sandwich', 'roll', 'shawarma', 'thali', 'meal', 'meals', 'tiffin', 'canteen',
      'cheesecake', 'pastry', 'dessert', 'ice cream', 'icecream', 'cake', 'donut',
      'juice', 'shake', 'smoothie', 'chai', 'pub',
      'swish', 'eatclub', 'faasos', 'behrouz', 'ovenstory', 'box8',
      # Hinglish. "mess" is the standard word for a bachelor's monthly food plan.
      'चाय'], 'Food & Dining', '🍽️'),
    # Travel before Transportation: a flight/hotel is a trip, not a daily commute.
    (['flight', 'airline', 'indigo', 'vistara', 'spicejet', 'airbnb', 'oyo',
      'makemytrip', 'goibibo', 'yatra', 'irctc', 'holiday', 'vacation', 'trip',
      'visa fee', 'passport'], 'Travel', '✈️'),
    (['uber', 'ola', 'rapido', 'fuel', 'petrol', 'diesel', 'metro', 'bus', 'taxi',
      'cab', 'auto', 'fastag', 'toll', 'parking', 'train ticket',
      'rickshaw', 'riksha', 'ricksha', 'e rickshaw', 'tempo', 'sharing auto',
      'gaadi', 'gadi', 'scooty', 'scooter', 'bike', 'cng', 'challan',
      'petrol pump', 'diesel pump', 'puncture', 'servicing',
      'ऑटो', 'रिक्शा', 'बस', 'पेट्रोल', 'गाड़ी'], 'Transportation', '🚗'),
    (['electricity', 'water bill', 'gas cylinder', 'lpg', 'indane', 'internet',
      'broadband', 'wifi', 'recharge', 'bill payment', 'utility', 'airtel', 'jio',
      'vodafone', 'bsnl', 'dth', 'tata power', 'adani electricity',
      # "light bill" is the everyday Indian term for the electricity bill.
      'bijli', 'bijlee', 'bijli bill', 'light bill', 'paani bill', 'pani bill',
      'cylinder', 'silinder', 'gas cylinder', 'data pack', 'net pack',
      'mobile recharge', 'balance recharge',
      'बिजली', 'पानी का बिल', 'गैस', 'सिलेंडर', 'रिचार्ज'], 'Bills & Utilities', '💡'),
    (['hospital', 'clinic', 'doctor', 'dentist', 'pharmacy', 'chemist', 'medicine',
      'medical', 'mediplus', 'netmeds', 'pharmeasy', 'apollo', 'diagnostics',
      'lab test', 'gym', 'fitness', 'yoga',
      'dawa', 'dawai', 'davai', 'dava', 'davakhana', 'dawa khana',
      'checkup', 'jaanch', 'operation', 'injection',
      'दवा', 'दवाई', 'डॉक्टर', 'अस्पताल'], 'Healthcare', '🏥'),
    # Sports before Entertainment: a match ticket or a turf booking is sport, not cinema.
    (['football', 'cricket', 'badminton', 'tennis', 'basketball', 'volleyball',
      'squash', 'snooker', 'billiards', 'bowling', 'skating', 'swimming', 'turf',
      'sports', 'stadium', 'golf', 'gokart', 'go kart', 'karting', 'archery',
      'boxing', 'karate', 'martial arts', 'marathon', 'trampoline', 'paintball',
      'racquet', 'racket', 'sportswear', 'decathlon'], 'Sports', '🏅'),
    (['school', 'college', 'tuition', 'coaching', 'course', 'udemy', 'coursera',
      'education', 'exam fee', 'books', 'stationery',
      # Deliberately NOT a bare "fee"/"fees": bank SMS are full of processing and
      # late fees, which would all land in Education.
      'school fees', 'college fees', 'tuition fees', 'coaching fees', 'admission',
      'kitab', 'kitaab', 'notebook', 'padhai', 'form fee',
      'फीस', 'किताब', 'पढ़ाई', 'कोचिंग'], 'Education', '📚'),
    (['netflix', 'hotstar', 'spotify', 'prime video', 'movie', 'cinema', 'theatre',
      'gaming', 'entertainment', 'bookmyshow', 'pvr', 'inox', 'concert'],
     'Entertainment', '🎬'),
    (['amazon', 'flipkart', 'myntra', 'ajio', 'shopping', 'mall', 'clothes', 'shoes',
      'nykaa', 'meesho', 'electronics',
      'kapde', 'kapda', 'kapdey', 'chappal', 'joota', 'jute', 'jooti',
      'shirt', 'pant', 'jeans', 'kurta', 'saree', 'sari', 'charger', 'earphone',
      'कपड़े', 'जूता', 'चप्पल'], 'Shopping', '🛍️'),
    (['groww', 'zerodha', 'upstox', 'mutual fund', 'sip', 'stocks', 'investment',
      'trading', 'nps', 'ppf', 'निवेश'], 'Investment', '📈'),
    # Money lent, borrowed or sent home — not spending. "udhar" showed up in real
    # data with no category at all.
    (['udhar', 'udhaar', 'udhari', 'lena dena', 'paisa bheja', 'paise bheje',
      'ghar bheja', 'transfer', 'wapas kiya', 'lauta diya',
      'उधार', 'पैसे भेजे', 'ट्रांसफर'], 'Transfer', '💸'),
]

# Bank SMS TRUNCATE the merchant to ~11 characters, which defeats whole-word matching:
# "Blinkit Foods" arrives as "Blink Comme", "Zomato Cybersecurity" as "Zomato Cybs",
# "Amazon.in" as "Amazonin". These stems are matched START-anchored but open-ended
# (\bstem, no closing \b) so a truncated name still resolves.
#
# Stems must be DISTINCTIVE brand fragments, never ordinary words — open-ended matching
# on a short common word is exactly the substring bug this file already fixed once
# ("bus" would swallow "business"). Every entry below is a brand, minimum 3 characters.
BRAND_PREFIXES = [
    (['blink', 'bigbask', 'instamar', 'jiomart', 'dmart', 'zepto', 'grofer',
      'amazongroce', 'freshtoho', 'otipy'], 'Groceries', '🛒'),
    (['zomato', 'swiggy', 'eatclub', 'faasos', 'behrouz', 'ovenstory', 'dominos',
      'mcdonald', 'starbuck', 'chaayos', 'barbeque', 'haldiram', 'bikanerv',
      'restaur'],  # "279 Restaur" — an ordinary word cut off, not a brand
     'Food & Dining', '🍽️'),
    (['pvr', 'inox', 'cinepolis', 'bookmysho', 'netflix', 'hotstar', 'jiohotstar',
      'spotify', 'sonyliv', 'zee5'], 'Entertainment', '🎬'),
    (['makemytr', 'goibibo', 'yatra', 'irctc', 'cleartrip', 'ixigo', 'airbnb',
      'oyorooms', 'indigo6e'], 'Travel', '✈️'),
    (['1mg', 'tata1mg', 'pharmeas', 'netmeds', 'apollopha', 'medplus', 'practo',
      'cultfit', 'curefit'], 'Healthcare', '🏥'),
    (['amazonin', 'amazonse', 'amazonindi', 'flipkart', 'myntra', 'ajio', 'meesho',
      'nykaa', 'snapdeal', 'tatacliq'], 'Shopping', '🛍️'),
    (['groww', 'zerodha', 'upstox', 'angelone', 'kuvera', 'indmoney'], 'Investment', '📈'),
    (['airtel', 'jiopay', 'jiorecha', 'vodafone', 'bsnl', 'tatapower', 'adanielec',
      'torrentpo', 'mahadiscom',
      'utilit'],  # "Gpay Utilit" — "Utilities" cut off
     'Bills & Utilities', '💡'),
    (['lifestyle', 'reliancetr', 'shoppersst', 'westside', 'pantaloon', 'decathlo'],
     'Shopping', '🛍️'),
    (['uberindi', 'olacabs', 'rapido', 'fastag', 'indianoil', 'bharatpet',
      'hpcl', 'iocl'], 'Transportation', '🚗'),
]

# One compiled word-boundary regex per category, built once.
_COMPILED_KEYWORDS = None
_COMPILED_PREFIXES = None


# Devanagari letters (consonants + independent vowels) vs combining vowel signs.
# `\b` CANNOT be used on Devanagari: a matra such as "ू" is a combining mark, which
# Python does not count as a word character, so \bआलू\b never matches. These ranges give
# a proper boundary instead — a following LETTER blocks the match (आलू must not fire on
# आलूबुखारा, दाल must not fire on दालचीनी) while a following MATRA does not, so an
# inflected form like दालें still matches.
_DEV_LETTER = r'ऄ-हक़-य़'
_DEV_MATRA = r'ा-्॑-ॗॢ-ॣ'
_DEVANAGARI = re.compile(r'[ऀ-ॿ]')


# A few keywords are right in this audience's vocabulary but wrong in bank boilerplate.
# "auto" is a rickshaw when a user types it and a mandate when a bank does.
_NEGATIVE_CONTEXT = {
    'auto': r'(?!\s*(?:debit|pay|payment|renew|renewal|credit|sweep))',
}


def _bounded(word: str) -> str:
    """Wrap one keyword in the right boundary for its script."""
    if _DEVANAGARI.search(word):
        return (r'(?<![' + _DEV_LETTER + _DEV_MATRA + r'])'
                + re.escape(word) + r'(?![' + _DEV_LETTER + r'])')
    return r'\b' + re.escape(word) + r'\b' + _NEGATIVE_CONTEXT.get(word.lower(), '')


def _compiled_keywords():
    """Compile the keyword table into boundary-anchored regexes.

    Substring matching produced silent mis-categorisation ("Coca Cola" and
    "chocolate" -> Transportation via "ola"; "Bill Gates" -> Bills; "gossip" ->
    Investment via "sip"). Anchoring fixes that while still supporting multi-word
    phrases like "reliance fresh". Each keyword carries its OWN boundary because the
    two scripts need different ones.
    """
    global _COMPILED_KEYWORDS
    if _COMPILED_KEYWORDS is None:
        _COMPILED_KEYWORDS = [
            (re.compile('|'.join(_bounded(w) for w in words), re.I | re.U), name, icon)
            for words, name, icon in CATEGORY_KEYWORDS
        ]
    return _COMPILED_KEYWORDS


# The categories that mean "we could not tell", not "this is what it is". They must never
# be LEARNED into MerchantCategoryMap: an auto-learned global mapping outranks the keyword
# table for every user forever, so writing a fallback there cements a miss as a fact. That
# is how "Zomato Cybs", "Blinkit Foo", "Pvr Limited" and "Makemytrip" all became
# General Expense globally, at confidence 0.8, and stopped ever being re-evaluated.
PLACEHOLDER_CATEGORIES = {'general expense', 'other income', 'uncategorized',
                          'uncategorised', 'miscellaneous', 'other'}


def is_placeholder_category(category) -> bool:
    """True when a category carries no information about what the spend actually was."""
    name = getattr(category, 'name', category) or ''
    return str(name).strip().lower() in PLACEHOLDER_CATEGORIES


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


def default_category(transaction_type: str = 'expense') -> Category:
    """The "we could not tell" category for a transaction type.

    Used when a re-described transaction no longer matches anything: the old category
    described the OLD description and is now simply wrong, so falling back here is more
    honest than leaving a stale label in place.
    """
    is_expense = (transaction_type == 'expense')
    return Category.objects.get_or_create(
        name='General Expense' if is_expense else 'Other Income',
        is_expense=is_expense,
        defaults={'description': f'Auto-created category for {transaction_type}',
                  'icon': '💰' if is_expense else '💵'},
    )[0]


def _compiled_prefixes():
    """Compile the truncated-brand table. Start-anchored, deliberately not end-anchored."""
    global _COMPILED_PREFIXES
    if _COMPILED_PREFIXES is None:
        _COMPILED_PREFIXES = [
            (re.compile(r'\b(?:%s)' % '|'.join(re.escape(w) for w in stems), re.I), name, icon)
            for stems, name, icon in BRAND_PREFIXES
        ]
    return _COMPILED_PREFIXES


def categorize_from_text(text: str, is_expense: bool = True) -> Optional[Category]:
    """
    Derive a Category from free text (a description and/or merchant) via keyword
    matching. Returns None when nothing matches, so the caller keeps the existing
    category. Unlike get_or_create_category(), this creates NO MerchantCategoryMap
    rows, so it is safe to run on arbitrary user-typed descriptions.

    Whole words are tried first; only then the truncated-brand stems, so an exact word
    always beats a partial brand match.
    """
    if not text:
        return None
    for pattern, name, icon in _compiled_keywords():
        if pattern.search(text):
            return global_category(name, icon)
    for pattern, name, icon in _compiled_prefixes():
        if pattern.search(text):
            return global_category(name, icon)
    return None


def get_or_create_category(transaction_type: str, merchant: str = None,
                           category_name: str = None, user=None,
                           description: str = None) -> Category:
    """
    Resolve the best Category for a transaction.

    Priority:
    1. The user's own mapping for this merchant  (their correction always wins)
    2. A user-typed DESCRIPTION                  (they told us what this was)
    3. A global merchant mapping
    4. Keywords in the merchant / parser-supplied category name
    5. The "we could not tell" default

    The description outranks the GLOBAL map because a global mapping is a guess learned
    from other users' data, while a description is this user typing what they bought.
    It does not outrank their OWN mapping, which is an explicit correction.
    """
    is_expense = (transaction_type == 'expense')

    # 1. This user's explicit mapping.
    if merchant and user is not None:
        own = MerchantCategoryMap.objects.filter(
            user=user, merchant__name__iexact=str(merchant), is_user_defined=True
        ).select_related('category').first()
        if own and own.category:
            return own.category

    # 2. A description the user actually wrote.
    if description:
        from_description = categorize_from_text(description, is_expense=is_expense)
        if from_description:
            return from_description

    # 3. Global (and any remaining user) mapping.
    if merchant:
        mapped_category = MerchantCategoryMap.get_category_for_merchant(merchant, user)
        if mapped_category and not is_placeholder_category(mapped_category):
            return mapped_category

    # 4a. A category name supplied by the parser/LLM.
    if category_name:
        category = (Category.objects.filter(name__iexact=category_name).first()
                    or Category.objects.filter(name__icontains=category_name).first())
        if category:
            _learn_global_mapping(merchant, category)
            return category

    # 4b. Keywords in the merchant string. This used to be a second, divergent copy of
    # the keyword table using bare substring matching — the very bug word-boundary
    # matching was introduced to kill ("Motorola" -> Transportation via "ola",
    # "Bill Gates" -> Bills, "gossip" -> Investment). It now shares one table.
    if merchant:
        category = categorize_from_text(str(merchant), is_expense=is_expense)
        if category:
            _learn_global_mapping(merchant, category)
            return category

    # 5. Default. Deliberately NOT written to MerchantCategoryMap — see
    # _learn_global_mapping.
    default_name = 'General Expense' if is_expense else 'Other Income'
    icon = '💰' if is_expense else '💵'
    return Category.objects.get_or_create(
        name=default_name,
        is_expense=is_expense,
        defaults={'description': f'Auto-created category for {transaction_type}',
                  'icon': icon},
    )[0]


def _learn_global_mapping(merchant, category):
    """Record merchant -> category globally, but never a placeholder.

    An auto-learned GLOBAL mapping outranks the keyword table for every user and is never
    re-evaluated, so writing "we could not tell" there freezes a miss into a permanent
    fact. That is how truncated names like "Zomato Cybs", "Blinkit Foo", "Pvr Limited" and
    "Makemytrip" all ended up meaning General Expense for everyone.
    """
    if not merchant or not category or is_placeholder_category(category):
        return
    try:
        MerchantCategoryMap.update_or_create_mapping(
            merchant, category, user=None, is_user_defined=False
        )
    except Exception:
        pass  # categorisation must never break transaction creation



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
    # A transfer is categorised as one, so the ledger reads consistently and so the
    # category-name exclusion in analytics.services.transfers agrees with the is_transfer
    # flag. Without this a credit-card bill payment lands in an income category and reads
    # as earnings in the UI, even though no total counts it.
    if parsed_data.get('is_transfer'):
        category = Category.objects.filter(
            name__iexact='Transfer', user__isnull=True
        ).first() or get_or_create_category(
            parsed_data['type'], parsed_data.get('merchant'),
            parsed_data.get('category'), user)
    else:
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
                # Money between the user's own accounts. Recorded and balance-affecting,
                # but excluded from every spending/income total so a credit-card bill
                # payment is not counted on top of the purchases it settles.
                is_transfer=bool(parsed_data.get('is_transfer')),
                sms_hash=sms_hash,  # Store the unique hash
                source_sms=sms,     # explicit link, so the origin is never re-derived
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

    # Fire pushes (best-effort; never breaks transaction creation). A new expense can
    # also push a budget past a threshold, so that is re-checked here — it is the only
    # moment the number actually changes.
    try:
        from notifications.services import notify_budget_alert, notify_transaction_created
        notify_transaction_created(user, transaction)
        if transaction.transaction_type == 'expense':
            notify_budget_alert(user)
    except Exception:
        pass

    return transaction
