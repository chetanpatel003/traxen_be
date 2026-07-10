import re
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, Any


class TransactionParser:
    """Parse SMS messages to extract transaction information"""

    # ── OTP / verification — must be checked FIRST ─────────────────────────
    OTP_KEYWORDS = [
        'otp', 'one time password', 'one-time password',
        'do not share', 'dont share', "don't share",
        'verification code', 'verify code', 'secret code',
        'otp valid', 'otp expires', 'use code', 'enter code',
        'authentication code', '2fa', 'two factor',
        'is your otp', 'is the otp', 'secret otp',
    ]

    # ── Non-transactional patterns — reject before financial check ──────────
    REJECT_PATTERNS = [
        # Axis CC statement / mandate / autopay
        r'your statement for axis bank credit card',
        r'upi.mandate.*successfully (created|revoked)',
        r'autopay activation',
        r'you have received a upi.mandate collect request',
        # Balance alerts (no transaction happened)
        r'avg\.?\s*bal\.?\s*maintained',
        r'non-maintenance charges',
        # EMI reminders (not a debit yet)
        r'emi is due on',
        r'emi due on',
        # Promotional / offers
        r'click here to (view|download|pay)',
        r'offer ends on',
        r'to know more',
        # Trade confirmations (BSE/NSE)
        r'trade confirmation.*broker',
        r'traded value for',
        # Insurance reminders
        r'insurance reminder',
        r'insurance renewal',
        r'policy is due for renewal',
        # SBI non-transaction alerts
        r'yono access.*locked',
        r'wrong mpin',
        r'dear customer.*wherever you go',
        r'onlinesbi is now yono',
        # Card decline
        r'has been declined due to security',
        # Mandate creates (not debits)
        r'upi.mandate.*successfully created',
        r'mandate.*successfully (created|revoked|cancelled)',
    ]

    # ── Regex patterns ───────────────────────────────────────────────────────
    PATTERNS = {
        'debit': [
            # "sent/debited/deducted/spent/paid/withdrawn/charged [with/by] Rs.X"
            r'(?:sent|debited|deducted|spent|paid|withdrawn|charged)\s+(?:with\s+|by\s+)?(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Rs.X [has been] sent/debited/deducted/spent/paid/withdrawn/charged"
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+(?:has\s+been\s+)?(?:sent|debited|deducted|spent|paid|withdrawn|charged)',
            # "debit/purchase of Rs.X"
            r'(?:debit|purchase)\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "transaction/txn of Rs.X"
            r'(?:transaction|txn)\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "used for INR/Rs. X" (ICICI/Kotak CC)
            r'used\s+for\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "payment of Rs.X to"
            r'payment\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "debited for [text] of Rs.X" — SBI SI Fund Transfer
            r'debited\s+for\s+(?:[^₹\n]{0,40}?\s+of\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "charge/fee/penalty of Rs.X" — annual maintenance etc.
            r'(?:charge|charges|fee|penalty)\s+of\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Amount:Rs. X" — Dominos / food delivery order confirmations
            r'amount\s*[:=]\s*(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Spent INR X" (Axis CC — multiline, amount on line 1)
            r'^spent\s+(?:inr|rs\.?|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Spent USD/EUR/GBP X" (Axis CC foreign currency)
            r'^spent\s+(?:usd|eur|gbp|aed|sgd)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "INR X debited/deducted" — Axis/ICICI/HDFC mandate
            r'(?:inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+(?:has\s+been\s+)?(?:debited|deducted|spent|paid|charged|withdrawn)',
            # "BOI - Rs X has been Debited"
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+has\s+been\s+debited',
            # "received payment of Rs X" — insurance/merchant received (expense for user)
            r'received\s+payment\s+of\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
        ],
        'credit': [
            # "credited/received/deposited [with/by] Rs.X"
            r'(?:credited|received|deposited)\s+(?:with\s+|by\s+)?(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Rs.X [has been] credited/received/deposited"
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+(?:has\s+been\s+)?(?:credited|received|deposited)',
            # "credit of Rs.X"
            r'credit\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Credited INR X" — SBI loan credit format
            r'credited\s+(?:inr|rs\.?|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "refund of Rs.X" / "refunded Rs.X" — IRCTC/Blinkit refunds
            r'refund(?:ed)?\s+(?:of\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Amt X will be refunded" — IRCTC cancellation
            r'amt\s+(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+will\s+be\s+refunded',
        ],
        'balance': [
            r'(?:balance|bal|avbl\s*bal|available\s*balance|avl\s*(?:bal|limit))[\s:]+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{2})?)',
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{2})?)\s+(?:balance|bal)',
        ],
        'account': [
            r'a\/c\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'account\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'card\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'acct?\s+[xX*]*(\d{4,})',
            r'a\/c\s*[xX*]*(\d{4,})',
        ],
        'upi': [
            r'UPI[/-]([A-Za-z0-9@.\-]+)',
            r'VPA[/-]([A-Za-z0-9@.\-]+)',
            r'from\s+VPA\s+([A-Za-z0-9@.\-]+)',
        ],
    }

    # Known bank/financial institution senders
    KNOWN_SENDERS = [
        'SBIINB', 'HDFCBK', 'ICICIB', 'AXISBK', 'PNBSMS', 'BOISMS',
        'UNIONBK', 'KOTAKBK', 'YESBK', 'INDBNK', 'SCBANK', 'CBSSBI',
        'SBYONO', 'BOIIND', 'HDFCBN', 'IDFCFB', 'AXISBK',
        'PAYTM', 'GPAY', 'PHONEPE', 'AMAZNP', 'BHARTP',
        'ACKOGI',  # Acko Insurance
    ]

    @staticmethod
    def clean_amount(amount_str: str) -> Decimal:
        cleaned = amount_str.replace(',', '').strip()
        return Decimal(cleaned)

    @staticmethod
    def is_otp_sms(message: str) -> bool:
        message_lower = message.lower()
        return any(kw in message_lower for kw in TransactionParser.OTP_KEYWORDS)

    @staticmethod
    def is_rejected_pattern(message: str) -> bool:
        """Reject non-transactional bank SMS before financial check."""
        message_lower = message.lower()
        return any(re.search(p, message_lower) for p in TransactionParser.REJECT_PATTERNS)

    @staticmethod
    def is_financial_sms(sender: str, message: str) -> bool:
        if TransactionParser.is_otp_sms(message):
            return False
        if TransactionParser.is_rejected_pattern(message):
            return False

        sender_upper = sender.upper()
        if any(known in sender_upper for known in TransactionParser.KNOWN_SENDERS):
            return True

        financial_keywords = [
            'debited', 'credited', 'balance', 'account', 'transaction',
            'payment', 'transfer', 'upi', 'card', 'bank', 'withdrawn',
            'spent', 'charged', 'refund', 'debit', 'credit',
        ]
        message_lower = message.lower()
        return any(keyword in message_lower for keyword in financial_keywords)

    @staticmethod
    def extract_axis_cc_merchant(message: str) -> Optional[str]:
        """
        Extract merchant from Axis Bank CC multiline SMS format:
            Spent INR 119
            Axis Bank Card no. XX1015
            30-03-26 21:28:00 IST
            BLINK COMME        <- line index 3
            Avl Limit: INR 65388.88
        """
        lines = [l.strip() for l in message.strip().split('\n') if l.strip()]
        if (len(lines) >= 4
                and re.match(r'^spent\s+(?:inr|usd|eur|gbp|aed|rs\.?|₹)\s*[\d,]+', lines[0], re.IGNORECASE)
                and re.search(r'axis bank card', lines[1], re.IGNORECASE)):
            # Line 3 (index 3) is the merchant — clean it
            merchant = lines[3]
            # Remove trailing account/limit info
            merchant = re.sub(r'\s*avl.*$', '', merchant, flags=re.IGNORECASE).strip()
            if merchant and len(merchant) > 1:
                return merchant.title()
        return None

    @staticmethod
    def extract_hdfc_multiline_merchant(message: str) -> Optional[str]:
        """
        Extract merchant from HDFC UPI SMS:
            Sent Rs.70.00
            From HDFC Bank A/C *5873
            To MD FOODS  COMPANY   <- merchant
            On 27/06/26
        """
        lines = [l.strip() for l in message.strip().split('\n') if l.strip()]
        for i, line in enumerate(lines):
            if re.match(r'^to\s+', line, re.IGNORECASE):
                merchant = re.sub(r'^to\s+', '', line, flags=re.IGNORECASE).strip()
                if merchant and len(merchant) > 1:
                    return merchant.title()
        return None

    @staticmethod
    def parse_sms(sender: str, message: str) -> Optional[Dict[str, Any]]:
        """
        Parse SMS message and extract transaction details.
        Returns dict with: type, amount, description, account_hint, merchant, balance, upi_id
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

        # ── Amount + type extraction ────────────────────────────────────────
        for pattern in TransactionParser.PATTERNS['debit']:
            match = re.search(pattern, message, re.IGNORECASE | re.MULTILINE)
            if match:
                result['type'] = 'expense'
                result['amount'] = TransactionParser.clean_amount(match.group(1))
                break

        if not result['amount']:
            for pattern in TransactionParser.PATTERNS['credit']:
                match = re.search(pattern, message, re.IGNORECASE | re.MULTILINE)
                if match:
                    result['type'] = 'income'
                    result['amount'] = TransactionParser.clean_amount(match.group(1))
                    break

        # Credit card guard
        if result['type'] == 'income' and 'credit card' in message.lower():
            debit_override = ['spent', 'debited', 'charged', 'withdrawn', 'paid',
                              'has been charged', 'has been debited']
            if any(kw in message.lower() for kw in debit_override):
                result['type'] = 'expense'

        # ── Balance ────────────────────────────────────────────────────────
        for pattern in TransactionParser.PATTERNS['balance']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['balance'] = TransactionParser.clean_amount(match.group(1))
                break

        # ── Account number ─────────────────────────────────────────────────
        for pattern in TransactionParser.PATTERNS['account']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['account_hint'] = match.group(1)
                break

        # ── Merchant extraction ─────────────────────────────────────────────
        # 1. Axis CC multiline format
        merchant = TransactionParser.extract_axis_cc_merchant(message)

        # 2. HDFC UPI multiline "To MERCHANT" format
        if not merchant:
            merchant = TransactionParser.extract_hdfc_multiline_merchant(message)

        # 3. Standard inline patterns
        if not merchant:
            merchant_patterns = [
                r'(?:at|to|from)\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+on|\s+using|\s+via|\s+avl|\s+ref|\.|$)',
                r'(?:merchant|vendor)[\s:]+([A-Z][A-Za-z0-9\s&\-\.]{2,30})',
                r'payment\s+(?:of\s+)?(?:rs\.?\s*[\d,\.]+\s+)?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+via|\s+on|\.|$)',
                r'spent\s+on\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+using|\s+on|\.|$)',
                r'debited.*?at\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+on|\s+using|\s+via|\s+avl|\.|$)',
                r'paid.*?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,30}?)(?:\s+via|\s+on|\.|$)',
                # "Txn amt: INR X\nMerchant: NAME" (Axis AutoPay)
                r'merchant\s*:\s*([A-Za-z0-9\s&\-\.]{2,50})',
            ]
            for pattern in merchant_patterns:
                match = re.search(pattern, message, re.IGNORECASE)
                if match:
                    m = match.group(1).strip()
                    m = re.sub(r'\s+(?:ONLINE|PVT|LTD|LIMITED|INC|CORP)\.?$', '', m, flags=re.IGNORECASE)
                    m = re.sub(r'\s+(?:Avl|Bal|Balance|Ref|Not).*$', '', m, flags=re.IGNORECASE)
                    m = re.sub(r'\..*$', '', m)
                    if len(m) > 2:
                        merchant = m.title()
                        break

        if merchant:
            result['merchant'] = merchant

        # ── UPI ID ─────────────────────────────────────────────────────────
        for pattern in TransactionParser.PATTERNS['upi']:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                result['upi_id'] = match.group(1)
                break

        # ── Reject if no amount/type found ─────────────────────────────────
        if not result['amount'] or not result['type']:
            return None

        return result
