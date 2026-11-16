"""
Hybrid SMS Parser - Combines Rule-Based + AI/LLM Parsing
Layer 1: Rule-based (fast, deterministic)
Layer 2: LLM (handles edge cases, fuzzy matching)
Layer 3: Confidence resolver
Layer 4: Categorization
Layer 5: Learning system (apply user corrections)
"""

import json
import logging
import re
from typing import Optional, Dict, Any, Tuple
from decimal import Decimal
from datetime import datetime

from .parser import TransactionParser
from .learning_system import get_learning_system

logger = logging.getLogger(__name__)


class HybridSMSParser:
    """
    Production-ready hybrid parser combining rule-based + AI
    """
    
    # Category mapping for LLM
    CATEGORY_MAP = {
        'food': 'Food & Dining',
        'dining': 'Food & Dining',
        'restaurant': 'Food & Dining',
        'grocery': 'Food & Dining',
        'transport': 'Transportation',
        'fuel': 'Transportation',
        'taxi': 'Transportation',
        'uber': 'Transportation',
        'ola': 'Transportation',
        'shopping': 'Shopping',
        'amazon': 'Shopping',
        'flipkart': 'Shopping',
        'bill': 'Bills & Utilities',
        'utility': 'Bills & Utilities',
        'electricity': 'Bills & Utilities',
        'water': 'Bills & Utilities',
        'internet': 'Bills & Utilities',
        'recharge': 'Bills & Utilities',
        'entertainment': 'Entertainment',
        'movie': 'Entertainment',
        'netflix': 'Entertainment',
        'prime': 'Entertainment',
        'health': 'Healthcare',
        'medical': 'Healthcare',
        'hospital': 'Healthcare',
        'pharmacy': 'Healthcare',
        'education': 'Education',
        'course': 'Education',
        'book': 'Education',
        'travel': 'Travel',
        'flight': 'Travel',
        'hotel': 'Travel',
        'investment': 'Investment',
        'sip': 'Investment',
        'mutual fund': 'Investment',
        'stock': 'Investment',
        # NOTE: 'sent' and 'upi' were removed. UPI is a payment rail, not a category, and
        # every HDFC UPI debit reads "Sent Rs.… To <merchant> … SMS BLOCK UPI", so they
        # filed ordinary purchases under Transfer.
        'transfer': 'Transfer',
    }
    
    def __init__(self, use_llm: bool = True, llm_provider: str = 'openai'):
        """
        Initialize hybrid parser
        
        Args:
            use_llm: Enable LLM fallback (default: True)
            llm_provider: 'openai', 'anthropic', 'local' (default: 'openai')
        """
        self.use_llm = use_llm
        self.llm_provider = llm_provider
        self.rule_parser = TransactionParser()
        self.learning_system = get_learning_system()
        
        # Initialize LLM client if enabled
        if self.use_llm:
            self._init_llm_client()
    
    def _init_llm_client(self):
        """Initialize LLM client based on provider"""
        try:
            if self.llm_provider == 'openai':
                # For OpenAI v1.0+, we'll create client in the method
                # Just verify the library is available
                import openai
                self.llm_client = True  # Flag that OpenAI is available
            elif self.llm_provider == 'anthropic':
                import anthropic
                from django.conf import settings
                self.llm_client = anthropic.Anthropic(
                    api_key=getattr(settings, 'ANTHROPIC_API_KEY', None)
                )
            else:
                # Local/fallback
                self.llm_client = None
                logger.warning("LLM client not configured, using rule-based only")
        except ImportError as e:
            logger.warning(f"LLM library not installed: {e}")
            self.llm_client = None
            self.use_llm = False
    
    def parse(self, sender: str, message: str, user=None) -> Dict[str, Any]:
        """
        Main parsing function - orchestrates hybrid parsing
        
        Args:
            sender: SMS sender ID
            message: SMS message body
            user: Optional User object for applying learned mappings
            
        Returns:
            Parsed transaction data with confidence and metadata
        """
        result = {
            'parsed': False,
            'confidence': 0.0,
            'parser_used': None,
            'type': None,
            'amount': None,
            'merchant': None,
            'upi_id': None,
            'account_hint': None,
            'balance': None,
            'category': None,
            'description': message[:200],
            'raw_message': message,
            'sender': sender,
            'timestamp': datetime.now().isoformat(),
            'errors': [],
            'learning_applied': False,
            'learning_auto_applied': False
        }
        
        # Layer 1: Try rule-based parser first
        rule_result, rule_confidence = self._parse_with_rules(sender, message)
        
        if rule_result and rule_confidence >= 0.8:
            # High confidence from rules - use it
            result.update(rule_result)
            result['parsed'] = True
            result['confidence'] = rule_confidence
            result['parser_used'] = 'rule-based'
            
            # Add category if not present
            if not result.get('category'):
                result['category'] = self._categorize_transaction(result)
            
            # Layer 5: Apply learning system if user provided
            if user:
                result = self.learning_system.apply_learned_mappings(user, sender, result)
            
            logger.info(f"Parsed with rules (confidence: {rule_confidence})")
            return result
        
        # Layer 2: Try LLM parser for low confidence or failed parsing
        if self.use_llm and self.llm_client:
            try:
                llm_result, llm_confidence = self._parse_with_llm(sender, message)
                
                if llm_result and llm_confidence > rule_confidence:
                    # LLM has higher confidence
                    result.update(llm_result)
                    result['parsed'] = True
                    result['confidence'] = llm_confidence
                    result['parser_used'] = 'llm'
                    
                    # Layer 5: Apply learning system if user provided
                    if user:
                        result = self.learning_system.apply_learned_mappings(user, sender, result)
                    
                    logger.info(f"Parsed with LLM (confidence: {llm_confidence})")
                    return result
            except Exception as e:
                logger.warning(f"LLM parsing failed, falling back to rules: {e}")
                # Continue to use rule-based result
        
        # Layer 3: Merge results if both have partial data
        if rule_result and self.use_llm and self.llm_client:
            merged = self._merge_results(rule_result, rule_confidence, 
                                        llm_result if 'llm_result' in locals() else None,
                                        llm_confidence if 'llm_confidence' in locals() else 0.0)
            if merged:
                result.update(merged)
                result['parsed'] = True
                result['parser_used'] = 'hybrid'
                
                # Layer 5: Apply learning system if user provided
                if user:
                    result = self.learning_system.apply_learned_mappings(user, sender, result)
                
                logger.info(f"Parsed with hybrid (confidence: {result['confidence']})")
                return result
        
        # Fallback: Use whatever we got from rules
        if rule_result:
            result.update(rule_result)
            result['parsed'] = True
            result['confidence'] = rule_confidence
            result['parser_used'] = 'rule-based-partial'
            result['category'] = self._categorize_transaction(result)
            
            # Layer 5: Apply learning system if user provided
            if user:
                result = self.learning_system.apply_learned_mappings(user, sender, result)
            
            logger.warning(f"Partial parse (confidence: {rule_confidence})")
            return result
        
        # Complete failure
        result['errors'].append('Failed to parse with both rule-based and LLM')
        logger.error(f"Failed to parse SMS from {sender}")
        return result
    
    def _parse_with_rules(self, sender: str, message: str) -> Tuple[Optional[Dict], float]:
        """
        Parse using existing rule-based parser
        
        Returns:
            (parsed_data, confidence_score)
        """
        try:
            parsed = self.rule_parser.parse_sms(sender, message)
            
            if not parsed:
                return None, 0.0
            
            # Calculate confidence based on completeness
            confidence = self._calculate_rule_confidence(parsed)
            
            return parsed, confidence
            
        except Exception as e:
            logger.error(f"Rule-based parsing error: {e}")
            return None, 0.0
    
    def _calculate_rule_confidence(self, parsed: Dict) -> float:
        """Calculate confidence score for rule-based parsing"""
        score = 0.0
        
        # Essential fields
        if parsed.get('amount'):
            score += 0.4
        if parsed.get('type'):
            score += 0.4
        
        # Optional but valuable fields
        if parsed.get('merchant'):
            score += 0.1
        if parsed.get('account_hint'):
            score += 0.05
        if parsed.get('balance'):
            score += 0.05
        
        return min(score, 1.0)
    
    def _parse_with_llm(self, sender: str, message: str) -> Tuple[Optional[Dict], float]:
        """
        Parse using LLM with structured output
        
        Returns:
            (parsed_data, confidence_score)
        """
        if not self.llm_client:
            return None, 0.0
        
        try:
            if self.llm_provider == 'openai':
                return self._parse_with_openai(sender, message)
            elif self.llm_provider == 'anthropic':
                return self._parse_with_anthropic(sender, message)
            else:
                return None, 0.0
        except Exception as e:
            logger.error(f"LLM parsing error: {e}")
            return None, 0.0
    
    def _parse_with_openai(self, sender: str, message: str) -> Tuple[Optional[Dict], float]:
        """Parse using OpenAI GPT with function calling"""
        try:
            from openai import OpenAI
            client = OpenAI()  # Uses OPENAI_API_KEY from environment
            
            response = client.chat.completions.create(
                model="gpt-4o-mini",  # Using gpt-4o-mini (faster and cheaper)
                messages=[
                    {
                        "role": "system",
                        "content": self._get_llm_system_prompt()
                    },
                    {
                        "role": "user",
                        "content": f"Sender: {sender}\nMessage: {message}"
                    }
                ],
                tools=[{
                    "type": "function",
                    "function": {
                        "name": "parse_transaction",
                        "description": "Parse SMS transaction details",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": ["expense", "income", "balance"],
                                    "description": "Transaction type"
                                },
                                "amount": {
                                    "type": "number",
                                    "description": "Transaction amount"
                                },
                                "merchant": {
                                    "type": "string",
                                    "description": "Merchant or recipient name"
                                },
                                "upi_id": {
                                    "type": "string",
                                    "description": "UPI ID if present"
                                },
                                "account_hint": {
                                    "type": "string",
                                    "description": "Last 4 digits of account"
                                },
                                "balance": {
                                    "type": "number",
                                    "description": "Account balance if mentioned"
                                },
                                "category": {
                                    "type": "string",
                                    "description": "Transaction category"
                                },
                                "confidence": {
                                    "type": "number",
                                    "description": "Confidence score 0-1"
                                }
                            },
                            "required": ["type", "confidence"]
                        }
                    }
                }],
                tool_choice={"type": "function", "function": {"name": "parse_transaction"}}
            )
            
            # Extract function call arguments
            tool_call = response.choices[0].message.tool_calls[0]
            function_args = json.loads(tool_call.function.arguments)
            
            confidence = function_args.pop('confidence', 0.7)
            
            # Convert amount to Decimal if present
            if function_args.get('amount'):
                function_args['amount'] = Decimal(str(function_args['amount']))
            if function_args.get('balance'):
                function_args['balance'] = Decimal(str(function_args['balance']))
            
            # Map category
            if function_args.get('category'):
                function_args['category'] = self._map_category(function_args['category'])
            
            return function_args, confidence
            
        except Exception as e:
            logger.error(f"OpenAI parsing error: {e}")
            return None, 0.0
    
    def _parse_with_anthropic(self, sender: str, message: str) -> Tuple[Optional[Dict], float]:
        """Parse using Anthropic Claude"""
        try:
            prompt = f"""{self._get_llm_system_prompt()}

Sender: {sender}
Message: {message}

Return ONLY a JSON object with this exact structure:
{{
    "type": "expense|income|balance",
    "amount": <number or null>,
    "merchant": "<string or null>",
    "upi_id": "<string or null>",
    "account_hint": "<string or null>",
    "balance": <number or null>,
    "category": "<category name>",
    "confidence": <0.0 to 1.0>
}}"""
            
            response = self.llm_client.messages.create(
                model="claude-3-sonnet-20240229",
                max_tokens=500,
                messages=[{"role": "user", "content": prompt}]
            )
            
            # Extract JSON from response
            content = response.content[0].text
            # Find JSON in response
            start = content.find('{')
            end = content.rfind('}') + 1
            if start >= 0 and end > start:
                json_str = content[start:end]
                parsed = json.loads(json_str)
                
                confidence = parsed.pop('confidence', 0.7)
                
                # Convert amounts
                if parsed.get('amount'):
                    parsed['amount'] = Decimal(str(parsed['amount']))
                if parsed.get('balance'):
                    parsed['balance'] = Decimal(str(parsed['balance']))
                
                # Map category
                if parsed.get('category'):
                    parsed['category'] = self._map_category(parsed['category'])
                
                return parsed, confidence
            
            return None, 0.0
            
        except Exception as e:
            logger.error(f"Anthropic parsing error: {e}")
            return None, 0.0
    
    def _get_llm_system_prompt(self) -> str:
        """Get system prompt for LLM"""
        return """You are an expert at parsing Indian banking SMS messages.

Extract transaction details from SMS messages sent by banks, payment apps, and financial institutions.

Rules:
1. Identify transaction type: expense (debit/sent/paid), income (credit/received), or balance query
2. Extract exact amount in rupees
3. Identify merchant/recipient name
4. Extract UPI ID if present
5. Extract last 4 digits of account number
6. Extract balance if mentioned
7. Categorize the transaction (food, transport, shopping, bills, entertainment, etc.)
8. Provide confidence score (0.0 to 1.0) based on clarity of SMS

Handle variations:
- Different bank formats (SBI, HDFC, ICICI, Axis, etc.)
- UPI apps (Paytm, GPay, PhonePe)
- Typos and formatting issues
- Multiple languages (English, Hinglish)

Be precise with amounts and conservative with confidence scores."""
    
    def _merge_results(self, rule_result: Dict, rule_conf: float,
                      llm_result: Optional[Dict], llm_conf: float) -> Optional[Dict]:
        """
        Merge results from both parsers, taking best fields from each
        """
        if not rule_result:
            return llm_result
        if not llm_result:
            return rule_result
        
        merged = {}
        
        # For each field, take the one from higher confidence parser
        # or merge intelligently
        fields = ['type', 'amount', 'merchant', 'upi_id', 'account_hint', 'balance', 'category']
        
        for field in fields:
            rule_val = rule_result.get(field)
            llm_val = llm_result.get(field)
            
            if rule_val and llm_val:
                # Both have value - take from higher confidence
                merged[field] = rule_val if rule_conf >= llm_conf else llm_val
            elif rule_val:
                merged[field] = rule_val
            elif llm_val:
                merged[field] = llm_val
        
        # Calculate merged confidence
        merged_conf = max(rule_conf, llm_conf) * 0.9  # Slight penalty for merging
        
        return merged, merged_conf
    
    @staticmethod
    def _keyword_in(keyword: str, text: str) -> bool:
        """Whole-word match (optional plural), so 'sip' does not hit 'sipping'."""
        return re.search(r'\b' + re.escape(keyword) + r'(?:s|es)?\b', text) is not None

    def _categorize_transaction(self, parsed: Dict) -> str:
        """
        Categorize transaction based on parsed data
        """
        description = (parsed.get('description') or '').lower()
        merchant = (parsed.get('merchant') or '').lower()
        trans_type = (parsed.get('type') or '').lower()
        
        # Check keywords
        text = f"{description} {merchant}"
        
        for keyword, category in self.CATEGORY_MAP.items():
            if self._keyword_in(keyword, text):
                return category
        
        # Default categories
        if trans_type in ['expense', 'debit']:
            return 'General Expense'
        else:
            return 'Other Income'
    
    def _map_category(self, llm_category: str) -> str:
        """Map LLM category to our category names"""
        llm_cat_lower = llm_category.lower()
        
        for keyword, category in self.CATEGORY_MAP.items():
            if keyword in llm_cat_lower:
                return category
        
        return llm_category  # Return as-is if no mapping found


# Singleton instance
_hybrid_parser = None

def get_hybrid_parser(use_llm: bool = True, llm_provider: str = 'openai') -> HybridSMSParser:
    """Get or create hybrid parser instance"""
    global _hybrid_parser
    if _hybrid_parser is None:
        _hybrid_parser = HybridSMSParser(use_llm=use_llm, llm_provider=llm_provider)
    return _hybrid_parser
