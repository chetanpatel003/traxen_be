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
        # BILL / PAYMENT DUE REMINDERS — nothing has moved yet, so these are not
        # transactions. A credit-card bill notice carries a large amount ("Payment of INR
        # 61334.57 ... is due on 04-08-26"), so treating one as spend badly distorts both
        # the account balance and the month's totals.
        r'\bis due on\b',
        r'\bpayment (?:is )?due\b',
        r'\bminimum amount due\b',
        r'\btotal amount due\b',
        r'\bamount due\b',
        r'\bdue date\b',
        r'\bignore if (?:already )?paid\b',
        r'\bpay (?:by|before)\s+\d',
        r'\bkindly pay\b',
        r'\bplease pay\b',
        # FUTURE debits — announced, not yet made.
        r'\bwill be (?:debited|deducted|auto-?debited)\b',
        r'\bwould be debited\b',
        # Statements / bills being generated is not spending either.
        r'\b(?:statement|bill) (?:has been |is )?(?:generated|ready)\b',
        r'\byour (?:credit card )?(?:statement|bill) for\b',
        # EMI reminders (not a debit yet)
        r'emi is due on',
        r'emi due on',
        # Promotional / offers
        r'click here to (view|download|pay)',
        r'offer ends on',
        r'to know more',
        # EMI CONVERSION OFFERS. An invitation to turn an ALREADY-MADE purchase into
        # instalments — no money moves, and the purchase it names was often already
        # captured from its own SMS, so booking this too double-counts it. Seen as:
        # "Convert transaction of INR 10313 ... into FLEXI EMI ... Convert Now <link>".
        # Distinct from the existing 'emi is due on' patterns, which are reminders about
        # an EMI that already exists.
        r'convert\s+(?:your\s+)?(?:transaction|purchase|spends?|txn|amount)\b.{0,80}?\binto\b.{0,30}?\bemi\b',
        r'\bconvert now\b',
        # LOYALTY / REWARD POINTS. Points are not rupees. "400 Bonus Points = Rs200
        # credited to your Loyalty account" was being booked as 200 of income.
        r'\b(?:bonus|reward|loyalty)\s+points?\b',
        r'\bloyalty account\b',
        # NPS / PENSION UNIT ALLOTMENT. A statement that units were allotted against a
        # contribution, not a cash movement in the user's account.
        # "PRAN XX2548: Units for Arrear contribution of Rs.9356.00 credited with NAV..."
        r'\bpran\b.{0,60}\bunits?\b.{0,40}\bcontribution\b',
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

    # ── Internal transfers ──────────────────────────────────────────────────
    # Money moving between the user's OWN accounts is neither income nor spending —
    # counting it as either double-counts the same rupee. A credit-card bill payment is
    # the common case: the card's purchases were already booked as expenses when they
    # happened, so the payment that settles them must not be counted again.
    #
    # The row is still STORED and still moves the account balance — the card's
    # outstanding only clears because this credit lands on it. It is excluded from
    # totals, not from the ledger.
    TRANSFER_PATTERNS = [
        # "Payment of INR X has been received towards your <bank> Credit Card XXnnnn"
        r'received\s+towards\s+your\b[^.\n]{0,60}?\bcredit\s+card\b',
        # "Payment received towards your Card ending nnnn"
        r'received\s+towards\s+your\b[^.\n]{0,40}?\bcard\b',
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
            # "payment of Rs.X to/at/for <someone>" — money going OUT.
            # The amount must NOT be followed by a receipt verb. "Payment of INR 3179.67
            # has been received towards your Credit Card" is money arriving ON the card
            # (a bill payment), and letting this pattern claim it inverts the sign: the
            # card's purchases were already booked as expenses when they happened, so
            # booking the bill payment as one too counts the same rupees twice. Direction
            # is carried by the verb after the amount, not by the noun "payment".
            # `(?!\d|\.\d)` pins the amount to its full length first: without it the
            # engine simply backtracks to a shorter number ("3179.6") so that the
            # lookahead lands on "7 has been received" and passes anyway.
            r'payment\s+of\s+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)(?!\d|\.\d)'
            r'(?!\s+(?:has\s+|have\s+|had\s+|was\s+|is\s+)*(?:been\s+)?(?:received|credited))',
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
            # "credited for INR X ... by NAME thru UPI" — PNB UPI credit
            r'credited\s+for\s+(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "refund of Rs.X" / "refunded Rs.X" — IRCTC/Blinkit refunds
            r'refund(?:ed)?\s+(?:of\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
            # "Amt X will be refunded" — IRCTC cancellation
            r'amt\s+(\d+(?:,\d+)*(?:\.\d{1,2})?)\s+will\s+be\s+refunded',
            # "reversal/reversed of Rs.X" — failed-txn amount credited back
            r'(?:reversal|reversed)\s+(?:of\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)',
        ],
        'balance': [
            r'(?:avbl\s*bal|available\s*(?:balance|limit|credit\s*limit)|avl\s*(?:bal|limit|lmt)|a\/?c\s*bal|updated\s*balance|new\s*balance|total\s*balance|outstanding|balance|bal)[\s:.]+(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d{2})?)',
            r'(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*(?:\.\d{2})?)\s+(?:balance|bal)',
        ],
        'account': [
            r'a\/c\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'account\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            r'card\s+(?:no\.?)?\s*[xX*]*(\d{4,})',
            # "Ac XX1596" (PNB), "Acc 1234", "Acct XX1234". Was `acct?`, which demands
            # "acc" and so never matched the two-letter "Ac".
            r'\ba(?:c|cc|cct)\.?\s+[xX*]*(\d{4,})',
            r'a\/c\s*[xX*]*(\d{4,})',
        ],
        'upi': [
            r'UPI[/-]([A-Za-z0-9@.\-]+)',
            r'VPA[/-]([A-Za-z0-9@.\-]+)',
            r'from\s+VPA\s+([A-Za-z0-9@.\-]+)',
        ],
    }

    # Known bank/financial institution DLT sender codes (matched as a substring of
    # the full "XX-CODE-Y" sender). This is a fast-path allow-list; banks not listed
    # here still parse via the financial-keyword fallback in is_financial_sms().
    KNOWN_SENDERS = [
        # SBI
        'SBIINB', 'CBSSBI', 'SBYONO', 'SBICRD', 'ATMSBI', 'SBIUPI', 'SBIBNK',
        # HDFC
        'HDFCBK', 'HDFCBN',
        # ICICI
        'ICICIB', 'ICICIT',
        # Axis
        'AXISBK', 'AXISBN',
        # Kotak
        'KOTAKB', 'KOTAKBK',
        # IDFC FIRST
        'IDFCFB', 'IDFCBK',
        # IndusInd
        'INDUSB', 'INDUSI',
        # YES Bank
        'YESBK', 'YESBNK',
        # PNB
        'PNBSMS', 'PNBBNK',
        # Bank of Baroda
        'BOBTXN', 'BOBSMS', 'BOBIBN', 'BARODA',
        # Canara
        'CANBNK', 'CANARA',
        # Union Bank
        'UNIONBK', 'UNIONB',
        # Bank of India
        'BOISMS', 'BOIIND',
        # Indian Bank
        'INDBNK',
        # Federal Bank
        'FEDBNK',
        # Bandhan Bank
        'BANDHN',
        # RBL Bank
        'RBLBNK',
        # IDBI Bank
        'IDBIBK', 'IDBIBN',
        # AU Small Finance
        'AUBANK', 'AUSFBL',
        # UCO Bank
        'UCOBNK',
        # Standard Chartered
        'SCBANK',
        # Wallets / UPI apps
        'PAYTM', 'GPAY', 'PHONEPE', 'AMAZNP', 'BHARTP',
        # Insurance
        'ACKOGI',  # Acko Insurance
    ]

    # ── UPI (India-specific) ────────────────────────────────────────────────
    # Bank / PSP handles that follow the "@" in a VPA. Used to (a) recognise a
    # VPA and (b) pull a readable merchant name out of "<name>@<handle>", which
    # is how the vast majority of Indian UPI transactions carry the merchant.
    UPI_HANDLES = [
        'oksbi', 'okhdfcbank', 'okaxis', 'okicici', 'okbizaxis',
        'paytm', 'ptys', 'ptsbi', 'pthdfc', 'ptaxis', 'ybl', 'ibl', 'axl', 'apl',
        'axisbank', 'axisb', 'axis', 'hdfcbank', 'hdfc', 'icici', 'icicibank',
        'sbi', 'kotak', 'kmbl', 'kmb', 'indus', 'idfcbank', 'idfcfirst',
        'federal', 'fbl', 'yesbank', 'yesbankltd', 'yespay', 'yesg', 'rbl',
        'pnb', 'boi', 'cnrb', 'uboi', 'unionbank', 'unionbankofindia', 'uco',
        'barodampay', 'dbs', 'citi', 'citigold', 'aubank', 'airtel', 'axisgo',
        'freecharge', 'jupiteraxis', 'sliceaxis', 'fam', 'naviaxis', 'timecosmos',
        'yapl', 'waaxis', 'wahdfcbank', 'waicici', 'jio', 'ikwik', 'sib', 'dlb',
        'cred', 'yescred', 'rmhdfc', 'pockets', 'goaxb', 'abfspay', 'superyes',
    ]

    # VPA name-prefixes that are payment aggregators / QR ids, NOT merchant names.
    VPA_NON_MERCHANT_PREFIXES = (
        'paytmqr', 'bharatpe', 'razorpay', 'rzp', 'payu', 'billdesk', 'ccavenue',
        'q', 'qr', 'upi', 'collect', 'mab', 'cred', 'na', 'test', 'merchant',
        'phonepe', 'gpay', 'okgpay',
    )

    # If a matched "merchant" starts with one of these, it's a generic phrase
    # (e.g. "your account for order ...") and should be discarded.
    MERCHANT_STOP_PREFIXES = (
        'your account', 'your a c', 'your ac', 'your card', 'account', 'a c ',
        'self', 'the below', 'below account', 'your vpa', 'your upi', 'beneficiary',
    )

    # Reference / RRN / UTR / UPI-ref number extraction (India).
    REFERENCE_PATTERNS = [
        r'\b(?:upi\s*ref(?:erence)?\s*(?:no|number)?|ref(?:erence)?\s*(?:no|number)|rrn|utr|imps\s*ref|neft\s*ref|txn\s*(?:id|no|#)|transaction\s*(?:id|no))\b\s*[:.#=-]?\s*([A-Za-z0-9]{6,22})',
        r'\bref\b\s*[:.#=-]?\s*(\d{6,22})',
        # PNB: "(UPI:775620800463)" — the 12-digit UPI RRN
        r'\bupi\s*:\s*(\d{12})\b',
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
    def is_transfer_sms(message: str) -> bool:
        """True when the SMS describes money moving between the user's own accounts.

        Such a row is still recorded and still moves the balance; it is only kept out of
        spending and income totals, so the same rupee is never counted twice.
        """
        message_lower = message.lower()
        return any(re.search(p, message_lower) for p in TransactionParser.TRANSFER_PATTERNS)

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
    def extract_thru_party(message: str) -> Optional[str]:
        """
        Counterparty in PNB UPI alerts, which name it before "thru":
            "credited for INR 3050.00 on ... by RAJENDRA SINGH thru UPI"  -> payer
            "debited INR 1200.00 Dt ... to NAGENDRA PURI G thru UPI:..."   -> payee
        Without this the generic "to X" pattern picks up the footer
        "Fwd this SMS to 9264092640 to block UPI-PNB" and names the payee "Block Upi-Pnb".
        """
        m = re.search(r'\b(?:by|to)\s+([A-Za-z][A-Za-z.\s]{1,40}?)\s+thru\b', message, re.IGNORECASE)
        if not m:
            return None
        name = re.sub(r'\s+', ' ', m.group(1)).strip()
        return name.title() if len(name) > 1 else None

    @staticmethod
    def extract_reference_no(message: str) -> Optional[str]:
        """Extract a UPI ref / RRN / UTR / txn id (India). Returns the token or None."""
        for pattern in TransactionParser.REFERENCE_PATTERNS:
            m = re.search(pattern, message, re.IGNORECASE)
            if m:
                ref = m.group(1).strip()
                if len(ref) >= 6:
                    return ref
        return None

    @staticmethod
    def extract_vpa_merchant(message: str) -> Optional[str]:
        """
        Pull a readable merchant name out of a UPI VPA, e.g.
            'zomato@paytm'        -> 'Zomato'
            'swiggy.payu@ybl'     -> 'Swiggy'
            'paytmqr281...@paytm' -> None   (aggregator QR id, not a real name)
            '9876543210@ybl'      -> None   (numeric handle)
        """
        handle_group = '|'.join(re.escape(h) for h in TransactionParser.UPI_HANDLES)
        vpa_re = re.compile(
            rf'\b([a-z0-9][a-z0-9._-]{{2,30}})@(?:{handle_group})\b',
            re.IGNORECASE,
        )
        for m in vpa_re.finditer(message):
            name = m.group(1)
            base = re.split(r'[._-]', name)[0]        # segment before . _ -
            base = re.sub(r'\d+$', '', base)           # drop trailing digits
            if not base or base.lower() in TransactionParser.VPA_NON_MERCHANT_PREFIXES:
                continue
            letters = sum(c.isalpha() for c in base)
            if letters < 3:
                continue                               # cryptic / numeric id
            return base.title()
        return None

    @staticmethod
    def clean_merchant(m: Optional[str]) -> Optional[str]:
        """Normalise a raw merchant string: reduce VPAs, drop generic phrases."""
        if not m:
            return None
        m = m.strip()
        # If it still contains a VPA, reduce to the readable name.
        if '@' in m:
            vpa = TransactionParser.extract_vpa_merchant(m)
            if vpa:
                return vpa
            m = m.split('@')[0].strip()
        low = m.lower()
        for p in TransactionParser.MERCHANT_STOP_PREFIXES:
            if low.startswith(p):
                return None
        return m if len(m) >= 3 else None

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
            'reference_no': None,
            'is_transfer': False,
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

        # ── Internal transfer ──────────────────────────────────────────────
        result['is_transfer'] = TransactionParser.is_transfer_sms(message)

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

        # 3. PNB "by/to NAME thru UPI"
        if not merchant:
            merchant = TransactionParser.extract_thru_party(message)

        # 4. Standard inline patterns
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

        # 4. UPI VPA merchant (India — merchant is embedded in "<name>@<handle>")
        if not merchant:
            merchant = TransactionParser.extract_vpa_merchant(message)

        # Normalise: reduce any leftover VPA to its name, drop generic phrases.
        merchant = TransactionParser.clean_merchant(merchant)
        if merchant:
            result['merchant'] = merchant

        # ── Reference / RRN / UTR / UPI ref ─────────────────────────────────
        result['reference_no'] = TransactionParser.extract_reference_no(message)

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
