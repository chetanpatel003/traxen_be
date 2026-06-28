import re
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, Any


class TransactionParser:
    """Parse SMS messages to extract transaction information"""
    
    # Common bank SMS patterns
    PATTERNS = {
        'debit': [
            # "debited/spent/paid/charged/sent/withdrawn [with] Rs.X"
            r'(?:sent|debited|spent|paid|withdrawn|charged)\s+(?:with\s+|by\s+)?(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Rs.X [has been] debited/spent/paid/withdrawn/sent/charged"
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+(?:has\s+been\s+)?(?:sent|debited|spent|paid|withdrawn|charged)',
            # "debit/purchase of Rs.X"
            r'(?:debit|purchase)\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "transaction/txn of Rs.X"
            r'(?:transaction|txn)\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "used for INR/Rs. X" (ICICI/Kotak CC format)
            r'used\s+for\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "A/c is debited by Rs.X" already caught above, but also "debited with Rs.X on"
            # "debited/paid/charged for [text] of Rs.X" — SBI SI Fund Transfer format
            r'(?:debited|paid|charged)\s+(?:for|towards)\s+(?:[^₹\n]*?\s+of\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "charge/fee of Rs.X" — annual maintenance charge format
            r'(?:charge|charges|fee|penalty)\s+of\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
        ],
        'credit': [
            # "credited/received/deposited [with/by] Rs.X"
            r'(?:credited|received|deposited)\s+(?:with\s+|by\s+)?(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Rs.X [has been] credited/received/deposited"
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+(?:has\s+been\s+)?(?:credited|received|deposited)',
            # "credit of Rs.X"
            r'(?:credit)\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
        ],
        'balance': [
            r'(?:balance|bal|avbl bal|available balance)[\s:]+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{2})?)',
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{2})?)\s+(?:balance|bal)',
        ],
        'account': [
            r'a\/c\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'account\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'card\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
        ],
        'merchant': [
            r'(?:at|to|from)\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30})',
            r'(?:merchant|vendor)[\s:]+([A-Z][A-Za-z0-9\s&\-\.]{2,30})',
        ],
        'upi': [
            r'UPI[/-]([A-Za-z0-9@\.\-]+)',
            r'VPA[/-]([A-Za-z0-9@\.\-]+)',
        ],
        'date': [
            r'(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})',
            r'(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})',
        ]
    }
    
    # Known bank/financial institution senders
    KNOWN_SENDERS = [
        'SBIINB', 'HDFCBK', 'ICICIB', 'AXISBK', 'PNBSMS', 'BOISMS',
        'UNIONBK', 'KOTAKBK', 'YESBK', 'INDBNK', 'SCBANK',
        'PAYTM', 'GPAY', 'PHONEPE', 'AMAZNP', 'BHARTP'
    ]
    
    @staticmethod
    def clean_amount(amount_str: str) -> Decimal:
        """Clean and convert amount string to Decimal"""
        cleaned = amount_str.replace(',', '').strip()
        return Decimal(cleaned)
    
    # Keywords that conclusively identify an OTP / verification message.
    # These must be checked BEFORE any financial-keyword check so that
    # OTP messages that mention amounts (e.g. "txn of INR X") are rejected.
    OTP_KEYWORDS = [
        'otp', 'one time password', 'one-time password',
        'do not share', 'dont share', "don't share",
        'verification code', 'verify code', 'secret code',
        'otp valid', 'otp expires', 'use code', 'enter code',
        'authentication code', '2fa', 'two factor',
    ]

    @staticmethod
    def is_otp_sms(message: str) -> bool:
        """Return True if the message is an OTP / verification SMS."""
        message_lower = message.lower()
        return any(kw in message_lower for kw in TransactionParser.OTP_KEYWORDS)

    @staticmethod
    def is_financial_sms(sender: str, message: str) -> bool:
        """Check if SMS is from a financial institution"""
        # Reject OTP messages even if they mention amounts
        if TransactionParser.is_otp_sms(message):
            return False

        sender_upper = sender.upper()

        # Check known senders
        if any(known in sender_upper for known in TransactionParser.KNOWN_SENDERS):
            return True

        # Check for financial keywords
        financial_keywords = [
            'debited', 'credited', 'balance', 'account', 'transaction',
            'payment', 'transfer', 'upi', 'card', 'bank', 'withdrawn',
            'spent', 'charged',
        ]
        message_lower = message.lower()
        return any(keyword in message_lower for keyword in financial_keywords)
    
    @staticmethod
    def parse_sms(sender: str, message: str) -> Optional[Dict[str, Any]]:
        """
        Parse SMS message and extract transaction details
        Returns dict with: type, amount, description, account_hint, merchant
        """
        if not TransactionParser.is_financial_sms(sender, message):
            return None
        
        result = {
            'type': None,
            'amount': None,
            'description': message[:200],
            'account_hint': None,
            'merchant': None,
            'balance': None,
            'upi_id': None,
        }
        
        # Determine transaction type and extract amount
        for pattern in TransactionParser.PATTERNS['debit']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['type'] = 'expense'
                result['amount'] = TransactionParser.clean_amount(match.group(1))
                break
        
        # Also check for "payment of Rs.X to" pattern
        if not result['amount']:
            payment_pattern = r'payment\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{2})?)'
            match = re.search(payment_pattern, message, re.IGNORECASE)
            if match:
                result['type'] = 'expense'
                result['amount'] = TransactionParser.clean_amount(match.group(1))
        
        if not result['amount']:
            for pattern in TransactionParser.PATTERNS['credit']:
                match = re.search(pattern, message, re.IGNORECASE)
                if match:
                    result['type'] = 'income'
                    result['amount'] = TransactionParser.clean_amount(match.group(1))
                    break

        # Credit card guard: if a credit pattern fired but the message is about a
        # credit card transaction (not a balance credit), override to 'expense'.
        # The word "credit" in "credit card" is not a deposit signal; debit keywords
        # such as "spent", "charged", "debited" or "has been charged" confirm an expense.
        if result['type'] == 'income' and 'credit card' in message.lower():
            debit_override_keywords = [
                'spent', 'debited', 'charged', 'withdrawn', 'paid',
                'has been charged', 'has been debited',
            ]
            if any(kw in message.lower() for kw in debit_override_keywords):
                result['type'] = 'expense'

        # Extract balance
        for pattern in TransactionParser.PATTERNS['balance']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['balance'] = TransactionParser.clean_amount(match.group(1))
                break
        
        # Extract account number
        for pattern in TransactionParser.PATTERNS['account']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['account_hint'] = match.group(1)
                break
        
        # Extract merchant/vendor with improved patterns
        merchant_patterns = [
            r'(?:at|to|from)\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+on|\s+using|\s+via|\s+Avl|\.|$)',
            r'(?:merchant|vendor)[\s:]+([A-Z][A-Za-z0-9\s&\-\.]{2,30})',
            r'payment\s+(?:of\s+)?(?:rs\.?\s*\d+(?:,\d+)*(?:\.\d{2})?\s+)?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+via|\s+on|\.|$)',
            r'spent\s+on\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+using|\s+on|\.|$)',
            r'debited.*?at\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+on|\s+using|\s+via|\s+Avl|\.|$)',
            r'paid.*?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+via|\s+on|\.|$)',
        ]
        
        for pattern in merchant_patterns:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                merchant = match.group(1).strip()
                # Clean up merchant name - remove common suffixes and balance info
                merchant = re.sub(r'\s+(?:ONLINE|PVT|LTD|LIMITED|INC|CORP)\.?$', '', merchant, flags=re.IGNORECASE)
                merchant = re.sub(r'\s+(?:Avl|Bal|Balance).*$', '', merchant, flags=re.IGNORECASE)
                merchant = re.sub(r'\..*$', '', merchant)  # Remove anything after a dot
                
                # Only accept if it looks like a valid merchant name
                if len(merchant) > 2:
                    result['merchant'] = merchant.title()  # Proper case
                    break
        
        # Extract UPI ID
        for pattern in TransactionParser.PATTERNS['upi']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['upi_id'] = match.group(1)
                break
        
        # Return None if we couldn't extract essential info
        if not result['amount'] or not result['type']:
            return None
        
        return result
