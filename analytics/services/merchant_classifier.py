"""
Classifies a transaction payee as PLATFORM (merchant/business, e.g. Swiggy,
Amazon) or PERSONAL (a P2P transfer to an individual).

Python port of the reference `MerchantClassifier`, adapted to the signals we
actually have server-side:
  - `is_verified`  : our curated-merchant flag (equivalent to the MCC/whitelist
                     "definitely a business" signal) — checked first.
  - personal-name regex (S/O, D/O, W/O) — the strong Indian-KYC PERSONAL signal.
  - merchant VPA prefixes (when a VPA is available).
  - fuzzy + substring match against a curated brand whitelist.
  - crowd frequency: distinct users who transacted with this payee (a payee seen
    across many users is structurally a business, not a personal name).
  - default -> PERSONAL (safer to under-report platform spend than to label a
    friend as a brand).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PLATFORM = 'platform'
PERSONAL = 'personal'


@dataclass
class ClassificationResult:
    type: str          # 'platform' | 'personal'
    confidence: float  # 0.0 - 1.0
    reason: str        # which rule fired (for debugging / swipe-to-correct UI)


# ── Signal: personal name pattern (S/O, D/O, W/O) ───────────────────────────
PERSONAL_NAME_REGEX = re.compile(r'\b(S\s?/?\s?O|D\s?/?\s?O|W\s?/?\s?O)\b', re.IGNORECASE)

# ── Signal: merchant-only UPI VPA prefixes/patterns ─────────────────────────
MERCHANT_VPA_PATTERNS = [
    re.compile(r'^paytmqr', re.IGNORECASE),
    re.compile(r'^ptyes', re.IGNORECASE),
    re.compile(r'^ptaxis', re.IGNORECASE),
    re.compile(r'merchant', re.IGNORECASE),
    re.compile(r'\.rzp@', re.IGNORECASE),   # Razorpay-routed merchants
    re.compile(r'@rzp', re.IGNORECASE),
    re.compile(r'cashfree', re.IGNORECASE),
    re.compile(r'\.payu@', re.IGNORECASE),
    re.compile(r'bharatpe', re.IGNORECASE),
]

# ── Signal: curated brand whitelist (normalized: uppercase, no separators) ──
MERCHANT_WHITELIST = {
    "SWIGGY", "ZOMATO", "DOMINOS", "PIZZAHUT", "STARBUCKS", "AMAZON", "FLIPKART",
    "MYNTRA", "JIO", "AIRTEL", "VODAFONEIDEA", "BLINKIT", "ZEPTO", "INSTAMART",
    "BIGBASKET", "UBER", "OLA", "RAPIDO", "NETFLIX", "SPOTIFY", "HOTSTAR",
    "PAYTMMALL", "NYKAA", "AJIO", "CRED", "MAKEMYTRIP", "GOIBIBO", "IRCTC",
    "DECATHLON", "IKEA", "RELIANCEDIGITAL", "CROMA", "PVR", "INOX", "BOOKMYSHOW",
    "MCDONALDS", "KFC", "BURGERKING", "SUBWAY", "CAFECOFFEEDAY",
    "MEESHO", "TATACLIQ", "APOLLOPHARMACY", "PHARMEASY", "NETMEDS", "1MG",
}

CROWD_FREQUENCY_THRESHOLD = 15   # distinct users
FUZZY_MATCH_THRESHOLD = 0.85


def normalize(raw: str) -> str:
    """Uppercase and strip everything but A-Z0-9 (for whitelist matching)."""
    return re.sub(r'[^A-Z0-9]', '', (raw or '').upper())


def _levenshtein(a: str, b: str) -> int:
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return 1.0 - (_levenshtein(a, b) / max(len(a), len(b)))


def _whitelist_hit(normalized_name: str):
    """Return (brand, score) for the best whitelist match, or (None, 0)."""
    if not normalized_name:
        return None, 0.0
    # Substring match first — catches "AMAZONPAYLATER", "SWIGGYINSTAMART", etc.
    for brand in MERCHANT_WHITELIST:
        if len(brand) >= 4 and brand in normalized_name:
            return brand, 1.0
    # Fuzzy fallback
    best = max(MERCHANT_WHITELIST, key=lambda w: _similarity(normalized_name, w))
    score = _similarity(normalized_name, best)
    return (best, score) if score >= FUZZY_MATCH_THRESHOLD else (None, score)


def classify(
    payee_raw_name: str,
    vpa: str | None = None,
    mcc: str | None = None,
    is_verified: bool = False,
    crowd_count: int | None = None,
) -> ClassificationResult:
    """Classify a payee. First match wins (see module docstring for order)."""
    normalized = normalize(payee_raw_name)

    # 0. Curated merchant (our verified flag) — definitely a business.
    if is_verified:
        return ClassificationResult(PLATFORM, 0.99, 'curated_merchant')

    # 1. Personal name pattern (KYC) — strongest PERSONAL signal.
    if payee_raw_name and PERSONAL_NAME_REGEX.search(payee_raw_name):
        return ClassificationResult(PERSONAL, 0.97, 'personal_name_pattern')

    # 2. MCC present — direct card-merchant signal.
    if mcc:
        return ClassificationResult(PLATFORM, 0.99, 'mcc_present')

    # 3. Merchant VPA pattern.
    if vpa and any(p.search(vpa) for p in MERCHANT_VPA_PATTERNS):
        return ClassificationResult(PLATFORM, 0.90, 'merchant_vpa_pattern')

    # 4. Whitelist (substring or fuzzy).
    brand, score = _whitelist_hit(normalized)
    if brand:
        return ClassificationResult(PLATFORM, round(min(score, 0.98), 2), f'whitelist_match:{brand}')

    # 5. Crowd frequency.
    if crowd_count is not None and crowd_count >= CROWD_FREQUENCY_THRESHOLD:
        confidence = min(0.7 + (min(crowd_count, 1000) / 1000.0) * 0.25, 0.95)
        return ClassificationResult(PLATFORM, round(confidence, 2), f'crowd_frequency:{crowd_count}')

    # 6. Default — under-report platform spend rather than mislabel a friend.
    return ClassificationResult(PERSONAL, 0.60, 'default_fallback')
