"""
Async SMS Processing Queue with Caching and Idempotency
"""

import hashlib
import json
import logging
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction as db_transaction
from django.contrib.auth.models import User

from .hybrid_parser import get_hybrid_parser
from .models import SMSMessage
from .transaction_creator import create_transaction_from_sms
from transaction.models import Transaction

logger = logging.getLogger(__name__)


class AsyncSMSProcessor:
    """
    Production-ready async SMS processor with:
    - Idempotent processing (hash-based deduplication)
    - Result caching
    - Queue management
    - Error handling
    """
    
    CACHE_TTL = 86400  # 24 hours
    CACHE_PREFIX = 'sms_parse:'
    HASH_PREFIX = 'sms_hash:'
    
    def __init__(self, use_llm: bool = True):
        self.parser = get_hybrid_parser(use_llm=use_llm)
    
    def generate_sms_hash(self, sender: str, message: str, timestamp: str) -> str:
        """
        Generate unique hash for SMS to prevent duplicates
        
        Args:
            sender: SMS sender ID
            message: SMS body
            timestamp: ISO timestamp
            
        Returns:
            SHA256 hash string
        """
        unique_string = f"{sender}|{message}|{timestamp}"
        return hashlib.sha256(unique_string.encode('utf-8')).hexdigest()
    
    def is_duplicate(self, sms_hash: str) -> bool:
        """
        Check if SMS has already been processed
        
        Args:
            sms_hash: SMS hash
            
        Returns:
            True if duplicate, False otherwise
        """
        # Check cache first
        cache_key = f"{self.HASH_PREFIX}{sms_hash}"
        if cache.get(cache_key):
            return True
        
        # Check database
        if Transaction.objects.filter(sms_hash=sms_hash).exists():
            # Cache for future checks
            cache.set(cache_key, True, self.CACHE_TTL)
            return True
        
        return False
    
    def mark_as_processed(self, sms_hash: str):
        """Mark SMS as processed in cache"""
        cache_key = f"{self.HASH_PREFIX}{sms_hash}"
        cache.set(cache_key, True, self.CACHE_TTL)
    
    def get_cached_parse_result(self, sms_hash: str) -> Optional[Dict]:
        """
        Get cached parse result
        
        Args:
            sms_hash: SMS hash
            
        Returns:
            Cached result or None
        """
        cache_key = f"{self.CACHE_PREFIX}{sms_hash}"
        return cache.get(cache_key)
    
    def cache_parse_result(self, sms_hash: str, result: Dict):
        """Cache parse result"""
        cache_key = f"{self.CACHE_PREFIX}{sms_hash}"
        cache.set(cache_key, result, self.CACHE_TTL)
    
    @db_transaction.atomic
    def process_sms(self, user: User, sender: str, message: str, 
                   timestamp: str, sms_hash: Optional[str] = None) -> Dict[str, Any]:
        """
        Process SMS with full pipeline:
        1. Generate hash
        2. Check for duplicates
        3. Check cache
        4. Parse with hybrid parser
        5. Create transaction
        6. Cache result
        
        Args:
            user: User object
            sender: SMS sender
            message: SMS body
            timestamp: ISO timestamp
            sms_hash: Pre-computed hash (optional)
            
        Returns:
            Processing result with status and data
        """
        result = {
            'status': 'pending',
            'sms_hash': None,
            'transaction_id': None,
            'parsed_data': None,
            'errors': [],
            'processing_time_ms': 0
        }
        
        start_time = datetime.now()
        
        try:
            # Step 1: Generate hash
            if not sms_hash:
                sms_hash = self.generate_sms_hash(sender, message, timestamp)
            result['sms_hash'] = sms_hash
            
            # Step 2: Check for duplicates
            if self.is_duplicate(sms_hash):
                result['status'] = 'duplicate'
                result['errors'].append('SMS already processed')
                logger.info(f"Duplicate SMS detected: {sms_hash[:16]}...")
                return result
            
            # Step 3: Check cache
            cached = self.get_cached_parse_result(sms_hash)
            if cached:
                result['status'] = 'cached'
                result['parsed_data'] = cached
                logger.info(f"Using cached parse result: {sms_hash[:16]}...")
                
                # Still create transaction if not exists
                if not Transaction.objects.filter(sms_hash=sms_hash).exists():
                    transaction = self._create_transaction(user, sender, message, 
                                                          timestamp, cached, sms_hash)
                    if transaction:
                        result['transaction_id'] = transaction.id
                        result['status'] = 'success'
                
                return result
            
            # Step 4: Parse with hybrid parser
            logger.info(f"Parsing SMS from {sender}...")
            parsed_data = self.parser.parse(sender, message)
            result['parsed_data'] = self._serialize_parsed_data(parsed_data)
            
            # Step 5: Cache parse result
            self.cache_parse_result(sms_hash, result['parsed_data'])
            
            # Step 6: Create transaction if parsing succeeded
            if parsed_data.get('parsed') and parsed_data.get('amount'):
                transaction = self._create_transaction(user, sender, message,
                                                      timestamp, parsed_data, sms_hash)
                if transaction:
                    result['transaction_id'] = transaction.id
                    result['status'] = 'success'
                    self.mark_as_processed(sms_hash)
                else:
                    result['status'] = 'parse_success_create_failed'
                    result['errors'].append('Transaction creation failed')
            else:
                result['status'] = 'parse_failed'
                result['errors'].append('Could not parse transaction details')
                result['errors'].extend(parsed_data.get('errors', []))
            
        except Exception as e:
            result['status'] = 'error'
            result['errors'].append(str(e))
            logger.error(f"SMS processing error: {e}", exc_info=True)
        
        finally:
            # Calculate processing time
            end_time = datetime.now()
            result['processing_time_ms'] = int((end_time - start_time).total_seconds() * 1000)
        
        return result
    
    def _create_transaction(self, user: User, sender: str, message: str,
                           timestamp: str, parsed_data: Dict, sms_hash: str) -> Optional[Transaction]:
        """
        Create transaction from parsed data
        
        Args:
            user: User object
            sender: SMS sender
            message: SMS body
            timestamp: ISO timestamp
            parsed_data: Parsed transaction data
            sms_hash: SMS hash
            
        Returns:
            Transaction object or None
        """
        try:
            # Create SMS message record
            received_at = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            sms = SMSMessage.objects.create(
                user=user,
                sender=sender,
                message_body=message,
                received_at=received_at
            )
            
            # Create transaction using existing creator
            transaction = create_transaction_from_sms(user, sms, parsed_data)
            
            if transaction:
                # Update with hash and metadata
                transaction.sms_hash = sms_hash
                transaction.save()
                
                # Update SMS record
                sms.transaction_created = True
                sms.processed = True
                sms.save()
                
                logger.info(f"Transaction created: {transaction.id}")
                return transaction
            else:
                sms.processed = True
                sms.error_message = 'Could not create transaction'
                sms.save()
                return None
                
        except Exception as e:
            logger.error(f"Transaction creation error: {e}", exc_info=True)
            return None
    
    def _serialize_parsed_data(self, parsed_data: Dict) -> Dict:
        """Serialize parsed data for caching (convert Decimal to float)"""
        serialized = {}
        for key, value in parsed_data.items():
            if isinstance(value, Decimal):
                serialized[key] = float(value)
            elif isinstance(value, datetime):
                serialized[key] = value.isoformat()
            else:
                serialized[key] = value
        return serialized


# Singleton instance
_processor = None

def get_sms_processor(use_llm: bool = True) -> AsyncSMSProcessor:
    """Get or create SMS processor instance"""
    global _processor
    if _processor is None:
        _processor = AsyncSMSProcessor(use_llm=use_llm)
    return _processor


# Celery task for async processing (if Celery is installed)
try:
    from celery import shared_task
    
    @shared_task(bind=True, max_retries=3)
    def process_sms_async(self, user_id: int, sender: str, message: str, timestamp: str):
        """
        Celery task for async SMS processing
        
        Args:
            user_id: User ID
            sender: SMS sender
            message: SMS body
            timestamp: ISO timestamp
        """
        try:
            user = User.objects.get(id=user_id)
            processor = get_sms_processor(use_llm=True)
            result = processor.process_sms(user, sender, message, timestamp)
            return result
        except Exception as e:
            logger.error(f"Async processing error: {e}")
            # Retry with exponential backoff
            raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))
    
except ImportError:
    # Celery not installed
    process_sms_async = None
    logger.info("Celery not installed, async processing unavailable")
