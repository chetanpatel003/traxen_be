"""
Enhanced Merchant Name Cleaner
Provides advanced cleaning and normalization of merchant names from SMS messages
"""

import re
from typing import Optional, List
from difflib import SequenceMatcher


class EnhancedMerchantCleaner:
    """
    Advanced merchant name cleaning and normalization.
    Removes noise, normalizes formatting, and handles variations.
    """
    
    # Business suffixes to remove (case-insensitive)
    BUSINESS_SUFFIXES = [
        r'\bPVT\.?\s*LTD\.?',
        r'\bPRIVATE\s+LIMITED',
        r'\bLIMITED',
        r'\bLTD\.?',
        r'\bINC\.?',
        r'\bCORP\.?',
        r'\bCORPORATION',
        r'\bLLC\.?',
        r'\bCOMPANY',
        r'\bCO\.?',
        r'\bONLINE',
        r'\bPUBLIC',
        r'\bPRIVATE',
    ]
    
    # Noise patterns to remove
    NOISE_PATTERNS = [
        # Balance information
        r'\s*(?:Avl|Bal|Balance|Available)\s*(?:Bal)?[\s:]*(?:Rs\.?|INR|₹)?\s*[\d,]+(?:\.\d{2})?',
        r'\s*(?:Rs\.?|INR|₹)\s*[\d,]+(?:\.\d{2})?\s*(?:Avl|Bal|Balance)',
        
        # Account numbers and masked numbers
        r'\s*A/C\s*(?:No\.?)?\s*[xX*]*\d+',
        r'\s*Account\s*(?:No\.?)?\s*[xX*]*\d+',
        r'\s*Card\s*(?:No\.?)?\s*[xX*]*\d+',
        r'\s*XX+\d+',
        r'\s*\*+\d+',
        
        # Date patterns
        r'\s+on\s+\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?',
        r'\s+dated\s+\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?',
        
        # Transaction references
        r'\s*Ref\.?\s*(?:No\.?)?\s*[A-Z0-9]+',
        r'\s*Txn\.?\s*(?:No\.?)?\s*[A-Z0-9]+',
        r'\s*UPI\s*Ref\.?\s*[A-Z0-9]+',
        
        # Common SMS noise
        r'\s+using\s+.*$',
        r'\s+via\s+.*$',
        r'\s+through\s+.*$',
        r'\s+at\s+\d{2}:\d{2}.*$',
    ]
    
    # Special characters to remove (except specific ones)
    SPECIAL_CHARS_PATTERN = r'[^\w\s&\-\.\']'
    
    # Maximum merchant name length
    MAX_LENGTH = 50
    
    def __init__(self):
        """Initialize the merchant cleaner"""
        # Compile regex patterns for efficiency
        self.suffix_patterns = [
            re.compile(pattern, re.IGNORECASE) 
            for pattern in self.BUSINESS_SUFFIXES
        ]
        self.noise_patterns = [
            re.compile(pattern, re.IGNORECASE) 
            for pattern in self.NOISE_PATTERNS
        ]
        self.special_chars_re = re.compile(self.SPECIAL_CHARS_PATTERN)
    
    def clean_merchant_name(self, raw_name: str) -> str:
        """
        Clean and normalize a merchant name.
        
        Args:
            raw_name: Raw merchant name from SMS
            
        Returns:
            Cleaned and normalized merchant name
        """
        if not raw_name or not isinstance(raw_name, str):
            return "Unknown"
        
        cleaned = raw_name.strip()
        
        # Step 1: Remove noise patterns (balance info, account numbers, dates)
        for pattern in self.noise_patterns:
            cleaned = pattern.sub('', cleaned)
        
        # Step 2: Remove business suffixes
        for pattern in self.suffix_patterns:
            cleaned = pattern.sub('', cleaned)
        
        # Step 3: Remove anything after a dot (often balance or extra info)
        dot_index = cleaned.find('.')
        if dot_index > 0:
            cleaned = cleaned[:dot_index]
        
        # Step 4: Remove special characters (except &, -, .)
        cleaned = self.special_chars_re.sub('', cleaned)
        
        # Step 5: Normalize whitespace
        cleaned = ' '.join(cleaned.split())
        
        # Step 6: Convert to title case
        cleaned = self.normalize_to_title_case(cleaned)
        
        # Step 7: Truncate if too long
        if len(cleaned) > self.MAX_LENGTH:
            cleaned = cleaned[:self.MAX_LENGTH].rsplit(' ', 1)[0]  # Break at word boundary
            if len(cleaned) < self.MAX_LENGTH - 3:
                cleaned += '...'
        
        # Return "Unknown" if cleaning resulted in empty or very short string
        if not cleaned or len(cleaned) < 2:
            return "Unknown"
        
        return cleaned
    
    def normalize_to_title_case(self, text: str) -> str:
        """
        Convert text to proper title case.
        Handles special cases like acronyms and common words.
        
        Args:
            text: Text to normalize
            
        Returns:
            Title-cased text
        """
        if not text:
            return text
        
        # List of words that should stay lowercase (unless at start)
        lowercase_words = {'and', 'or', 'the', 'a', 'an', 'of', 'in', 'on', 'at', 'to', 'for'}
        
        # List of common acronyms that should stay uppercase
        uppercase_words = {'ATM', 'UPI', 'POS', 'SMS', 'API', 'URL', 'ID', 'USA', 'UK', 'HDFC', 'ICICI', 'SBI', 'AXIS', 'PAY'}
        
        words = text.split()
        result = []
        
        for i, word in enumerate(words):
            word_upper = word.upper()
            
            # Check if it's a known acronym
            if word_upper in uppercase_words:
                result.append(word_upper)
            # Check if it's all caps and 2-4 letters (likely acronym)
            elif len(word) >= 2 and len(word) <= 4 and word.isupper():
                result.append(word.upper())
            # Check if it should be lowercase (not first word)
            elif i > 0 and word.lower() in lowercase_words:
                result.append(word.lower())
            # Regular title case
            else:
                result.append(word.capitalize())
        
        return ' '.join(result)
    
    def calculate_similarity(self, name1: str, name2: str) -> float:
        """
        Calculate similarity between two merchant names.
        Uses sequence matching for fuzzy comparison.
        
        Args:
            name1: First merchant name
            name2: Second merchant name
            
        Returns:
            Similarity score between 0.0 and 1.0
        """
        if not name1 or not name2:
            return 0.0
        
        # Normalize both names for comparison
        norm1 = name1.lower().strip()
        norm2 = name2.lower().strip()
        
        # Exact match
        if norm1 == norm2:
            return 1.0
        
        # Use SequenceMatcher for fuzzy matching
        return SequenceMatcher(None, norm1, norm2).ratio()
    
    def find_similar_names(self, name: str, existing_names: List[str], 
                          threshold: float = 0.85) -> List[tuple]:
        """
        Find similar merchant names from a list of existing names.
        
        Args:
            name: Merchant name to match
            existing_names: List of existing merchant names
            threshold: Minimum similarity score (0.0 to 1.0)
            
        Returns:
            List of tuples (existing_name, similarity_score) sorted by score
        """
        if not name or not existing_names:
            return []
        
        matches = []
        for existing in existing_names:
            similarity = self.calculate_similarity(name, existing)
            if similarity >= threshold:
                matches.append((existing, similarity))
        
        # Sort by similarity score (highest first)
        matches.sort(key=lambda x: x[1], reverse=True)
        
        return matches
    
    def extract_merchant_from_sms(self, sms_text: str) -> Optional[str]:
        """
        Extract and clean merchant name from SMS text.
        Uses common patterns to identify merchant mentions.
        
        Args:
            sms_text: Full SMS message text
            
        Returns:
            Cleaned merchant name or None
        """
        if not sms_text:
            return None
        
        # Patterns to extract merchant name
        merchant_patterns = [
            r'(?:at|to|from)\s+([A-Z][A-Za-z0-9\s&\-\.]{2,50}?)(?:\s+on|\s+using|\s+via|\s+Avl|\.|$)',
            r'(?:merchant|vendor)[\s:]+([A-Z][A-Za-z0-9\s&\-\.]{2,50})',
            r'payment\s+(?:of\s+)?(?:Rs\.?\s*[\d,]+(?:\.\d{2})?\s+)?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,50}?)(?:\s+via|\s+on|\.|$)',
            r'spent\s+on\s+([A-Z][A-Za-z0-9\s&\-\.]{2,50}?)(?:\s+using|\s+on|\.|$)',
            r'debited.*?at\s+([A-Z][A-Za-z0-9\s&\-\.]{2,50}?)(?:\s+on|\s+using|\s+via|\s+Avl|\.|$)',
            r'paid.*?to\s+([A-Z][A-Za-z0-9\s&\-\.]{2,50}?)(?:\s+via|\s+on|\.|$)',
        ]
        
        for pattern in merchant_patterns:
            match = re.search(pattern, sms_text, re.IGNORECASE)
            if match:
                raw_merchant = match.group(1).strip()
                # Clean the extracted merchant name
                cleaned = self.clean_merchant_name(raw_merchant)
                if cleaned and cleaned != "Unknown":
                    return cleaned
        
        return None


# Singleton instance
_merchant_cleaner = None


def get_merchant_cleaner() -> EnhancedMerchantCleaner:
    """Get or create the merchant cleaner singleton instance"""
    global _merchant_cleaner
    if _merchant_cleaner is None:
        _merchant_cleaner = EnhancedMerchantCleaner()
    return _merchant_cleaner
