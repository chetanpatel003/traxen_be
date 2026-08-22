"""
Batch SMS Processing Module for Initial Sync
Optimized for handling large volumes of SMS messages efficiently

Security & Privacy:
- All API calls use HTTPS in production (configured in settings)
- SMS content is never logged to prevent data leakage
- Only sender and timestamp are logged for debugging
- Raw SMS messages are not stored locally on frontend
- Temporary data is cleared after sync completion
"""

import hashlib
import logging
from typing import List, Dict, Any, Tuple
from decimal import Decimal
from datetime import datetime, timedelta
from django.utils import timezone
from django.db import transaction as db_transaction
from django.core.cache import cache
from django.contrib.auth.models import User

from .models import SMSMessage, PendingTransaction
from .hybrid_parser import get_hybrid_parser
from transaction.models import Merchant, Category
from sms_parser.analytics_tracker import AnalyticsTracker

logger = logging.getLogger(__name__)


class BatchSMSProcessor:
    """
    Optimized batch processor for SMS messages during initial sync
    
    Features:
    - Efficient batch processing (50 SMS at a time)
    - Duplicate detection using SMS hash
    - Rate limiting to prevent abuse
    - Progress tracking
    - Error handling and recovery
    """
    
    # Configuration
    BATCH_SIZE = 50
    MAX_SMS_PER_SYNC = 500
    RATE_LIMIT_WINDOW = 3600  # 1 hour in seconds
    MAX_SYNCS_PER_WINDOW = 100  # Increased for development/testing
    DUPLICATE_CHECK_WINDOW_DAYS = 60  # Check for duplicates in last 60 days
    # Same sender+body arriving again within this window is the SAME SMS reported by
    # two capture paths (their timestamps differ by a second), not a repeat event.
    DUPLICATE_NEAR_WINDOW_MINUTES = 15
    
    def __init__(self, user: User, use_llm: bool = True):
        """
        Initialize batch processor
        
        Args:
            user: User object for whom SMS are being processed
            use_llm: Whether to use LLM parser (default: True)
        """
        self.user = user
        self.parser = get_hybrid_parser(use_llm=use_llm)
        self.stats = {
            'total': 0,
            'successful': 0,
            'failed': 0,
            'duplicates': 0,
            'pending_review': 0,
            'processing_time': 0
        }
    
    def generate_sms_hash(self, sender: str, message: str, timestamp: datetime) -> str:
        """
        Generate unique hash for SMS to detect duplicates
        
        Args:
            sender: SMS sender ID
            message: SMS message body
            timestamp: SMS timestamp
            
        Returns:
            SHA256 hash string
        """
        # The timestamp is deliberately EXCLUDED. The same SMS can be delivered by two
        # capture paths (the background broadcast receiver and the in-app inbox sync)
        # whose timestamps differ by a second or two — including it made the hashes
        # differ, so dedup missed and duplicate transactions were created.
        # Bank SMS carry unique reference numbers, so an identical body from the same
        # sender is the same message, not a coincidence.
        unique_string = f"{sender}|{message}"
        return hashlib.sha256(unique_string.encode('utf-8')).hexdigest()
    
    def check_duplicate(self, sms_hash: str, sender: str, message: str, timestamp: datetime) -> bool:
        """
        Check if SMS is a duplicate
        
        Uses multiple strategies:
        1. Hash-based lookup (fastest)
        2. Database query for recent SMS
        
        Args:
            sms_hash: Pre-computed SMS hash
            sender: SMS sender
            message: SMS message body
            timestamp: SMS timestamp
            
        Returns:
            True if duplicate, False otherwise
        """
        # Strategy 1: Check cache for recent hashes (fastest)
        cache_key = f"sms_hash_{self.user.id}_{sms_hash}"
        if cache.get(cache_key):
            return True
        
        # Strategy 2: exact match (same sender, body AND timestamp) in the long window.
        cutoff_date = timezone.now() - timedelta(days=self.DUPLICATE_CHECK_WINDOW_DAYS)

        exists = SMSMessage.objects.filter(
            user=self.user,
            sender=sender,
            message_body=message,
            received_at=timestamp,
            received_at__gte=cutoff_date
        ).exists()

        # Strategy 3: same sender+body seen very recently, with a slightly DIFFERENT
        # timestamp. That is the double-capture case (background receiver + in-app
        # sync reporting the same SMS a second apart), which strategy 2 misses because
        # it requires an exact timestamp match. Scoped to a short window so a genuinely
        # repeated identical alert hours later is still recorded.
        if not exists:
            near_cutoff = timezone.now() - timedelta(minutes=self.DUPLICATE_NEAR_WINDOW_MINUTES)
            exists = SMSMessage.objects.filter(
                user=self.user,
                sender=sender,
                message_body=message,
                created_at__gte=near_cutoff,
            ).exists()

        if exists:
            # Cache this hash for future checks (1 hour TTL)
            cache.set(cache_key, True, timeout=3600)
            return True
        
        return False
    
    def check_rate_limit(self) -> Tuple[bool, str]:
        """
        Check if user has exceeded rate limit for initial sync
        Requirement 9.3: Track sync attempts per user
        
        Returns:
            (is_allowed, error_message)
        """
        cache_key = f"initial_sync_count_{self.user.id}"
        sync_count = cache.get(cache_key, 0)
        
        if sync_count >= self.MAX_SYNCS_PER_WINDOW:
            logger.warning(
                f"Rate limit exceeded for user {self.user.id}: "
                f"{sync_count} syncs in last hour"
            )
            return False, f"Rate limit exceeded. Maximum {self.MAX_SYNCS_PER_WINDOW} syncs per hour allowed."
        
        # Increment counter
        cache.set(cache_key, sync_count + 1, timeout=self.RATE_LIMIT_WINDOW)
        logger.info(f"Sync attempt {sync_count + 1}/{self.MAX_SYNCS_PER_WINDOW} for user {self.user.id}")
        return True, ""
    
    def process_batch(
        self,
        sms_messages: List[Dict[str, Any]],
        progress_callback=None
    ) -> Dict[str, Any]:
        """
        Process a batch of SMS messages efficiently
        
        Args:
            sms_messages: List of SMS message dicts with keys: sender, message, timestamp
            progress_callback: Optional callback function(processed, total, successful)
            
        Returns:
            Dictionary with processing results and pending transactions
        """
        start_time = timezone.now()
        
        # Check rate limit
        is_allowed, error_msg = self.check_rate_limit()
        if not is_allowed:
            return {
                'success': False,
                'error': error_msg,
                'stats': self.stats
            }
        
        # Limit total SMS count
        if len(sms_messages) > self.MAX_SMS_PER_SYNC:
            logger.warning(
                f"SMS count ({len(sms_messages)}) exceeds limit ({self.MAX_SMS_PER_SYNC}). "
                f"Processing first {self.MAX_SMS_PER_SYNC} messages."
            )
            sms_messages = sms_messages[:self.MAX_SMS_PER_SYNC]
        
        self.stats['total'] = len(sms_messages)
        pending_transactions = []
        
        # Process in batches
        for batch_start in range(0, len(sms_messages), self.BATCH_SIZE):
            batch_end = min(batch_start + self.BATCH_SIZE, len(sms_messages))
            batch = sms_messages[batch_start:batch_end]
            
            # Process this batch
            batch_results = self._process_single_batch(batch)
            pending_transactions.extend(batch_results)
            
            # Call progress callback
            if progress_callback:
                progress_callback(
                    processed=batch_end,
                    total=len(sms_messages),
                    successful=self.stats['successful']
                )
            
            logger.info(
                f"Processed batch {batch_start}-{batch_end}: "
                f"{len(batch_results)} transactions created"
            )
        
        # Calculate processing time
        end_time = timezone.now()
        self.stats['processing_time'] = (end_time - start_time).total_seconds()
        
        logger.info(
            f"Batch processing complete: {self.stats['successful']}/{self.stats['total']} successful, "
            f"{self.stats['duplicates']} duplicates, {self.stats['failed']} failed, "
            f"Time: {self.stats['processing_time']:.2f}s"
        )
        
        return {
            'success': True,
            'stats': self.stats,
            'pending_transactions': pending_transactions
        }
    
    def _process_single_batch(self, batch: List[Dict[str, Any]]) -> List[PendingTransaction]:
        """
        Process a single batch of SMS messages (internal method)
        
        Uses database transaction for atomicity
        
        Args:
            batch: List of SMS message dicts
            
        Returns:
            List of created PendingTransaction objects
        """
        pending_transactions = []

        for sms_data in batch:
            try:
                # Each SMS gets its own savepoint so a DB error in one
                # does not abort the surrounding transaction on PostgreSQL.
                with db_transaction.atomic():
                    pending_txn = self._process_single_sms(sms_data)
                    if pending_txn:
                        pending_transactions.append(pending_txn)
            except Exception as e:
                logger.error(f"Error processing SMS: {str(e)}", exc_info=True)
                self.stats['failed'] += 1

        return pending_transactions
    
    def _process_single_sms(self, sms_data: Dict[str, Any]) -> PendingTransaction:
        """
        Process a single SMS message (internal method)
        
        Args:
            sms_data: Dict with keys: sender, message, timestamp
            
        Returns:
            PendingTransaction object or None
        """
        sender = sms_data['sender']
        message = sms_data['message']
        timestamp = sms_data['timestamp']
        
        # Requirement 9.2: Don't log sensitive SMS content
        # Only log sender and timestamp for debugging, never the full message
        
        # Ensure timestamp is timezone-aware
        if timestamp.tzinfo is None:
            timestamp = timezone.make_aware(timestamp)
        
        # Generate SMS hash for duplicate detection
        sms_hash = self.generate_sms_hash(sender, message, timestamp)
        
        # Check for duplicates
        if self.check_duplicate(sms_hash, sender, message, timestamp):
            self.stats['duplicates'] += 1
            # Requirement 9.2: Don't log sensitive SMS content
            logger.debug(f"Duplicate SMS detected from {sender} at {timestamp}")
            return None
        
        # Create SMS message record
        sms_message = SMSMessage.objects.create(
            user=self.user,
            sender=sender,
            message_body=message,
            received_at=timestamp,
            processed=False
        )
        
        # Parse SMS using hybrid parser
        parsed_data = self.parser.parse(sender, message, user=self.user)
        
        # Check if parsing was successful
        if not parsed_data.get('parsed') or not parsed_data.get('amount'):
            # Parsing failed
            self.stats['failed'] += 1
            sms_message.processed = True
            sms_message.error_message = 'Could not parse transaction details'
            sms_message.save()
            
            # Track analytics for failed parse
            AnalyticsTracker.record_parsing_event(
                user=self.user,
                success=False,
                parser_used=parsed_data.get('parser_used', 'hybrid'),
                confidence=0.0,
                amount=0,
                auto_approved=False
            )
            
            # Requirement 9.2: Don't log sensitive SMS content
            logger.debug(f"Failed to parse SMS from {sender} at {timestamp}")
            return None
        
        # Get or create merchant — use get_or_create to avoid IntegrityError
        # on the unique Merchant.name field under concurrent requests.
        merchant = None
        merchant_name = parsed_data.get('merchant', '') or ''
        if merchant_name:
            try:
                normalized_name = Merchant.normalize_name(merchant_name)
                merchant, _ = Merchant.objects.get_or_create(
                    name=normalized_name,
                    defaults={'display_name': merchant_name, 'transaction_count': 0}
                )
            except Exception as e:
                logger.warning(f"Error creating merchant '{merchant_name}': {e}")
                merchant = None
        
        # Ensure merchant_raw is never None
        if not merchant_name:
            merchant_name = 'Unknown'
        
        # Get category
        category = None
        category_name = parsed_data.get('category')
        if category_name:
            category = Category.objects.filter(name__iexact=category_name).first()
        
        # Extract confidence scores
        overall_confidence = parsed_data.get('confidence', 0.0)
        amount_confidence = parsed_data.get('amount_confidence', overall_confidence)
        merchant_confidence = parsed_data.get('merchant_confidence', overall_confidence)
        category_confidence = parsed_data.get('category_confidence', overall_confidence)
        
        # Determine transaction type
        transaction_type = 'expense' if parsed_data.get('type') in ['expense', 'debit'] else 'income'
        
        # Create pending transaction
        pending_txn = PendingTransaction.objects.create(
            user=self.user,
            sms_message=sms_message,
            amount=parsed_data.get('amount'),
            merchant=merchant,
            merchant_raw=merchant_name,
            category=category,
            transaction_type=transaction_type,
            date=timestamp,
            description=f"From {sender}",
            overall_confidence=overall_confidence,
            amount_confidence=amount_confidence,
            merchant_confidence=merchant_confidence,
            category_confidence=category_confidence,
            parser_used=parsed_data.get('parser_used', 'hybrid'),
            status='pending'  # Keep as pending for user review
        )
        
        # Auto-approve: create the actual transaction via transaction_creator.
        # create_transaction_from_sms returns None ONLY when the transaction already
        # exists (duplicate content hash). In BOTH cases — newly created or already
        # present — the transaction is in the feed, so this pending is not a review
        # item and must be marked approved. Only a genuine exception leaves it
        # 'pending' for manual review.
        try:
            from .transaction_creator import create_transaction_from_sms
            actual_transaction = create_transaction_from_sms(
                user=self.user,
                sms=sms_message,
                parsed_data=parsed_data
            )
            pending_txn.status = 'approved'
            pending_txn.save()
            logger.debug(
                f"Auto-approved transaction ({'new' if actual_transaction else 'duplicate'}): "
                f"{transaction_type} ₹{parsed_data.get('amount')} from {merchant_name}"
            )
        except Exception as e:
            logger.error(f"Error auto-approving transaction: {e}")
            # Keep as pending ONLY on genuine failure — user can review manually
        
        # Mark SMS as processed
        sms_message.processed = True
        sms_message.transaction_created = True
        sms_message.save()
        
        # Track analytics for successful parse
        AnalyticsTracker.record_parsing_event(
            user=self.user,
            success=True,
            parser_used=parsed_data.get('parser_used', 'hybrid'),
            confidence=overall_confidence,
            amount=parsed_data.get('amount'),
            auto_approved=pending_txn.status == 'approved'
        )
        
        # Cache the SMS hash to prevent future duplicates
        cache_key = f"sms_hash_{self.user.id}_{sms_hash}"
        cache.set(cache_key, True, timeout=3600)
        
        # Count against the final status: auto-approved vs left for review.
        if pending_txn.status == 'approved':
            self.stats['successful'] += 1
        else:
            self.stats['pending_review'] += 1

        logger.debug(
            f"Processed SMS -> {pending_txn.status}: {transaction_type} ₹{parsed_data.get('amount')} "
            f"from {merchant_name} (confidence: {overall_confidence:.2f})"
        )
        
        return pending_txn
    
    def get_stats(self) -> Dict[str, Any]:
        """Get processing statistics"""
        return self.stats.copy()


def create_batch_processor(user: User, use_llm: bool = True) -> BatchSMSProcessor:
    """
    Factory function to create a batch processor instance
    
    Args:
        user: User object
        use_llm: Whether to use LLM parser
        
    Returns:
        BatchSMSProcessor instance
    """
    return BatchSMSProcessor(user=user, use_llm=use_llm)
