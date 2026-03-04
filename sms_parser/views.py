from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.contrib.auth.models import User
from django.utils import timezone
import json
from datetime import datetime, timedelta

from .models import SMSMessage
from .parser import TransactionParser
from .transaction_creator import create_transaction_from_sms
from .async_processor import get_sms_processor
from .analytics_tracker import AnalyticsTracker
from account.models import UserProfile


@csrf_exempt
@require_http_methods(["POST"])
def receive_sms(request):
    """
    Endpoint to receive SMS from Android app
    Expected JSON format:
    {
        "api_key": "your-secret-key",
        "sender": "SBIINB",
        "message": "Rs 500 debited from A/c XX1234 on 13-Nov-24",
        "timestamp": "2024-11-13T10:30:00",
        "user_id": 1
    }
    """
    try:
        data = json.loads(request.body)
        
        # Validate API key (you should set this in settings)
        from django.conf import settings
        api_key = data.get('api_key') or data.get('apiKey')  # Support both formats
        expected_key = getattr(settings, 'SMS_API_KEY', 'your-secret-key-change-this-in-production')
        if api_key != expected_key:
            return JsonResponse({'error': 'Invalid API key'}, status=401)
        
        # Get user
        user_id = data.get('user_id', 1)
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'User not found'}, status=404)
        
        # Parse timestamp
        timestamp_str = data.get('timestamp')
        if timestamp_str:
            received_at = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
        else:
            received_at = timezone.now()
        
        # Use hybrid processor for parsing and transaction creation
        # Set use_llm=True only if you have OPENAI_API_KEY configured
        from django.conf import settings
        use_llm = getattr(settings, 'USE_LLM_PARSER', False)
        processor = get_sms_processor(use_llm=use_llm)
        
        result = processor.process_sms(
            user=user,
            sender=data.get('sender', 'UNKNOWN'),
            message=data.get('message', ''),
            timestamp=timestamp_str
        )
        
        # Return appropriate response based on result
        if result['status'] == 'success':
            return JsonResponse({
                'status': 'success',
                'message': 'Transaction created',
                'transaction_id': result['transaction_id'],
                'parser_used': result['parsed_data'].get('parser_used'),
                'confidence': result['parsed_data'].get('confidence'),
                'processing_time_ms': result['processing_time_ms']
            })
        elif result['status'] == 'duplicate':
            return JsonResponse({
                'status': 'duplicate',
                'message': 'Transaction already exists (duplicate SMS)',
                'sms_hash': result['sms_hash']
            })
        elif result['status'] == 'parse_failed':
            return JsonResponse({
                'status': 'partial',
                'message': 'SMS saved but could not parse',
                'errors': result['errors'],
                'parsed_data': result['parsed_data']
            })
        else:
            return JsonResponse({
                'status': 'error',
                'message': 'Processing failed',
                'errors': result['errors']
            }, status=500)
            
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@require_http_methods(["GET"])
def sms_stats(request):
    """Get SMS processing statistics"""
    total = SMSMessage.objects.count()
    processed = SMSMessage.objects.filter(processed=True).count()
    transactions_created = SMSMessage.objects.filter(transaction_created=True).count()
    
    return JsonResponse({
        'total_sms': total,
        'processed': processed,
        'transactions_created': transactions_created,
        'pending': total - processed
    })


@csrf_exempt
@require_http_methods(["POST"])
def sync_transactions(request):
    """
    Sync transactions from SMS messages since last sync
    Expected JSON format:
    {
        "user_id": 1,
        "sms_messages": [
            {
                "sender": "SBIINB",
                "message": "Rs 500 debited from A/c XX1234 on 13-Nov-24",
                "timestamp": "2024-11-13T10:30:00"
            }
        ]
    }
    
    Returns pending transactions for user review and auto-approved transactions.
    """
    try:
        data = json.loads(request.body)
        
        # Get user
        user_id = data.get('user_id', 1)
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'User not found'}, status=404)
        
        # Get or create user profile
        profile, created = UserProfile.objects.get_or_create(user=user)
        
        # Get sync from date
        sync_from_date = profile.get_sync_from_date()
        
        # Process SMS messages
        sms_messages = data.get('sms_messages', [])
        results = {
            'total_sms': len(sms_messages),
            'successful': 0,
            'failed': 0,
            'duplicates': 0,
            'pending_transactions': [],
            'auto_approved': [],
            'errors': []
        }
        
        # Import PendingTransaction model
        from sms_parser.models import PendingTransaction
        from transaction.models import Merchant, Category
        
        # Use hybrid parser for parsing
        from .hybrid_parser import get_hybrid_parser
        from django.conf import settings
        use_llm = getattr(settings, 'USE_LLM_PARSER', False)
        parser = get_hybrid_parser(use_llm=use_llm)
        
        # Confidence threshold for auto-approval
        AUTO_APPROVE_THRESHOLD = 0.85
        
        for sms_data in sms_messages:
            try:
                # Parse timestamp and check if it's after last sync
                timestamp_str = sms_data.get('timestamp')
                if timestamp_str:
                    received_at = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                    # Make sure both dates are timezone-aware for comparison
                    if received_at.tzinfo is None:
                        received_at = timezone.make_aware(received_at)
                    
                    sync_from_date_aware = sync_from_date
                    if sync_from_date_aware.tzinfo is None:
                        sync_from_date_aware = timezone.make_aware(sync_from_date_aware)
                    
                    # Only process SMS messages after last sync
                    if received_at < sync_from_date_aware:
                        continue
                else:
                    received_at = timezone.now()
                
                sender = sms_data.get('sender', 'UNKNOWN')
                message = sms_data.get('message', '')
                
                # Check for duplicates
                import hashlib
                sms_hash = hashlib.sha256(f"{sender}|{message}|{timestamp_str}".encode('utf-8')).hexdigest()
                
                # Check if already processed
                if SMSMessage.objects.filter(
                    user=user,
                    sender=sender,
                    message_body=message,
                    received_at=received_at
                ).exists():
                    results['duplicates'] += 1
                    continue
                
                # Create SMS message record
                sms_message = SMSMessage.objects.create(
                    user=user,
                    sender=sender,
                    message_body=message,
                    received_at=received_at,
                    processed=False
                )
                
                # Parse SMS
                parsed_data = parser.parse(sender, message)
                
                if not parsed_data.get('parsed') or not parsed_data.get('amount'):
                    # Parsing failed
                    results['failed'] += 1
                    sms_message.processed = True
                    sms_message.error_message = 'Could not parse transaction details'
                    sms_message.save()
                    results['errors'].append({
                        'sms': message[:50] + '...',
                        'error': 'Parsing failed'
                    })
                    
                    # Track analytics for failed parse
                    AnalyticsTracker.record_parsing_event(
                        user=user,
                        success=False,
                        parser_used='hybrid',
                        confidence=0.0,
                        amount=0,
                        auto_approved=False
                    )
                    continue
                
                # Get or create merchant
                merchant_name = parsed_data.get('merchant', '')
                merchant = None
                if merchant_name:
                    merchant = Merchant.get_or_create_merchant(merchant_name)
                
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
                transaction_type = 'expense' if parsed_data.get('type') == 'debit' else 'income'
                
                # Create pending transaction
                pending_txn = PendingTransaction.objects.create(
                    user=user,
                    sms_message=sms_message,
                    amount=parsed_data.get('amount'),
                    merchant=merchant,
                    merchant_raw=merchant_name,
                    category=category,
                    transaction_type=transaction_type,
                    date=received_at,
                    description=f"From {sender}",
                    overall_confidence=overall_confidence,
                    amount_confidence=amount_confidence,
                    merchant_confidence=merchant_confidence,
                    category_confidence=category_confidence,
                    parser_used=parsed_data.get('parser_used', 'hybrid'),
                    status='pending'
                )
                
                # Check if should auto-approve
                if pending_txn.should_auto_approve(AUTO_APPROVE_THRESHOLD):
                    # Auto-approve high confidence transactions
                    from account.models import Account
                    account = Account.objects.filter(user=user, is_active=True).first()
                    
                    if account:
                        from transaction.models import Transaction
                        transaction = Transaction.objects.create(
                            user=user,
                            account=account,
                            category=category,
                            merchant=merchant,
                            merchant_raw=merchant_name,
                            transaction_type=transaction_type,
                            amount=parsed_data.get('amount'),
                            description=f"Auto-created from SMS: {sender}",
                            date=received_at,
                            is_auto=True,
                            sms_hash=sms_hash
                        )
                        
                        # Update pending transaction status
                        pending_txn.status = 'approved'
                        pending_txn.reviewed_at = timezone.now()
                        pending_txn.user_verified = False  # Auto-approved, not user verified
                        pending_txn.save()
                        
                        # Mark SMS as processed
                        sms_message.processed = True
                        sms_message.transaction_created = True
                        sms_message.save()
                        
                        # Track analytics for successful auto-approved parse
                        AnalyticsTracker.record_parsing_event(
                            user=user,
                            success=True,
                            parser_used=parsed_data.get('parser_used', 'hybrid'),
                            confidence=overall_confidence,
                            amount=parsed_data.get('amount'),
                            auto_approved=True
                        )
                        
                        results['auto_approved'].append({
                            'transaction_id': transaction.id,
                            'pending_transaction_id': pending_txn.id,
                            'amount': float(transaction.amount),
                            'merchant': merchant_name,
                            'confidence': overall_confidence
                        })
                        results['successful'] += 1
                    else:
                        # No account, keep as pending
                        # Track analytics for successful parse (pending review)
                        AnalyticsTracker.record_parsing_event(
                            user=user,
                            success=True,
                            parser_used=parsed_data.get('parser_used', 'hybrid'),
                            confidence=overall_confidence,
                            amount=parsed_data.get('amount'),
                            auto_approved=False
                        )
                        
                        results['pending_transactions'].append({
                            'id': pending_txn.id,
                            'amount': float(pending_txn.amount),
                            'merchant': merchant_name,
                            'category': category.name if category else None,
                            'confidence': overall_confidence,
                            'date': received_at.isoformat()
                        })
                        results['successful'] += 1
                else:
                    # Keep as pending for user review
                    # Track analytics for successful parse (pending review)
                    AnalyticsTracker.record_parsing_event(
                        user=user,
                        success=True,
                        parser_used=parsed_data.get('parser_used', 'hybrid'),
                        confidence=overall_confidence,
                        amount=parsed_data.get('amount'),
                        auto_approved=False
                    )
                    
                    results['pending_transactions'].append({
                        'id': pending_txn.id,
                        'amount': float(pending_txn.amount),
                        'merchant': merchant_name,
                        'category': category.name if category else None,
                        'confidence': overall_confidence,
                        'date': received_at.isoformat()
                    })
                    results['successful'] += 1
                    
            except Exception as e:
                results['failed'] += 1
                results['errors'].append({
                    'sms': sms_data.get('message', '')[:50] + '...',
                    'error': str(e)
                })
        
        # Update last sync timestamp
        profile.update_last_sync()
        
        return JsonResponse({
            'status': 'completed',
            'sync_timestamp': profile.last_synced_at.isoformat(),
            'results': results
        })
        
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@require_http_methods(["GET"])
def get_sync_info(request):
    """Get user's sync information"""
    user_id = request.GET.get('user_id', 1)
    
    try:
        user = User.objects.get(id=user_id)
        profile, created = UserProfile.objects.get_or_create(user=user)
        
        return JsonResponse({
            'user_id': user_id,
            'last_synced_at': profile.last_synced_at.isoformat() if profile.last_synced_at else None,
            'sync_enabled': profile.sync_enabled,
            'sync_from_date': profile.get_sync_from_date().isoformat()
        })
        
    except User.DoesNotExist:
        return JsonResponse({'error': 'User not found'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)
