"""
Money sources (the Home carousel) and manual cash management.

Read-only projection endpoints plus CRUD for CashCategory. Account balances and
transactions are NOT recomputed here — they come from the existing models, so an account
detail screen and Home always show the same underlying numbers (spec §41).
"""
from decimal import Decimal, InvalidOperation

from django.db.models import Sum, Q
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from account.cash_models import CashCategory
from account.models import Account
from account.money_sources import (
    account_to_source, cash_source, list_money_sources, CREDIT_CARD,
)
from transaction.models import Transaction


# ---------------------------------------------------------------- money sources

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def money_sources_view(request):
    """GET /api/money-sources/ — every money source for the Home carousel, in tile order."""
    return Response({'sources': list_money_sources(request.user)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def account_source_view(request, account_id):
    """
    GET /api/money-sources/account/<id>/ — one source's header data plus a period summary.

    Optional ?date_from=&date_to= scope the summary; without them it covers all time.
    """
    account = Account.objects.filter(user=request.user, id=account_id).select_related('type').first()
    if not account:
        return Response({'error': 'Account not found', 'code': 'NOT_FOUND'},
                        status=status.HTTP_404_NOT_FOUND)

    # Transfers between the user's own accounts are excluded: a credit-card bill
    # payment settles purchases that were already counted, so including it here
    # would count the same rupee twice.
    txns = Transaction.objects.filter(
        user=request.user, account=account, is_transfer=False)
    date_from = request.query_params.get('date_from')
    date_to = request.query_params.get('date_to')
    if date_from:
        txns = txns.filter(date__gte=date_from)
    if date_to:
        txns = txns.filter(date__lte=date_to)

    # Refunds reduce spend rather than counting as income, matching analytics (spec §20).
    income = txns.filter(transaction_type='income', is_refund=False).aggregate(
        s=Sum('amount'))['s'] or Decimal('0.00')
    expense = txns.filter(transaction_type='expense').aggregate(
        s=Sum('amount'))['s'] or Decimal('0.00')
    refunds = txns.filter(transaction_type='income', is_refund=True).aggregate(
        s=Sum('amount'))['s'] or Decimal('0.00')
    net_expense = Decimal(str(expense)) - Decimal(str(refunds))

    return Response({
        'source': account_to_source(account),
        'summary': {
            'income': str(Decimal(str(income)).quantize(Decimal('0.01'))),
            'expense': str(net_expense.quantize(Decimal('0.01'))),
            'net': str((Decimal(str(income)) - net_expense).quantize(Decimal('0.01'))),
            'transaction_count': txns.count(),
        },
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def account_insights_view(request, account_id):
    """
    GET /api/money-sources/account/<id>/insights/ — spending by category and top payees
    for one source, over the given period.

    Only real aggregates; nothing is invented to fill the screen (spec §54).
    """
    account = Account.objects.filter(user=request.user, id=account_id).first()
    if not account:
        return Response({'error': 'Account not found', 'code': 'NOT_FOUND'},
                        status=status.HTTP_404_NOT_FOUND)

    # Transfers between the user's own accounts are excluded: a credit-card bill
    # payment settles purchases that were already counted, so including it here
    # would count the same rupee twice.
    txns = Transaction.objects.filter(
        user=request.user, account=account, transaction_type='expense',
        is_transfer=False)
    date_from = request.query_params.get('date_from')
    date_to = request.query_params.get('date_to')
    if date_from:
        txns = txns.filter(date__gte=date_from)
    if date_to:
        txns = txns.filter(date__lte=date_to)

    by_category = (txns.values('category__id', 'category__name')
                   .annotate(total=Sum('amount')).order_by('-total')[:12])
    categories = [{
        'category_id': r['category__id'],
        'name': r['category__name'] or 'Uncategorised',
        'amount': str(Decimal(str(r['total'])).quantize(Decimal('0.01'))),
    } for r in by_category if r['total']]

    # Prefer the resolved merchant, fall back to the raw payee string from the SMS.
    merchants = {}
    for t in txns.select_related('merchant').only(
            'amount', 'merchant__name', 'merchant_raw', 'description'):
        name = (t.merchant.name if t.merchant else None) or t.merchant_raw or t.description
        if not name:
            continue
        merchants[name] = merchants.get(name, Decimal('0.00')) + Decimal(str(t.amount))
    top_merchants = [{'name': n, 'amount': str(a.quantize(Decimal('0.01')))}
                     for n, a in sorted(merchants.items(), key=lambda kv: kv[1], reverse=True)[:8]]

    total = sum((Decimal(c['amount']) for c in categories), Decimal('0.00'))
    return Response({
        'total_expense': str(total.quantize(Decimal('0.01'))),
        'categories': categories,
        'top_merchants': top_merchants,
    })


# ---------------------------------------------------------------- cash

class CashCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = CashCategory
        fields = ['id', 'name', 'amount', 'notes', 'date', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_name(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError('Give this cash a name.')
        return value

    def validate_amount(self, value):
        if value is None:
            raise serializers.ValidationError('Enter an amount.')
        if Decimal(str(value)) < 0:
            raise serializers.ValidationError('Cash cannot be negative.')
        return Decimal(str(value)).quantize(Decimal('0.01'))


def _cash_payload(user):
    cats = CashCategory.objects.filter(user=user, is_active=True)
    total = cats.aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    return {
        'total': str(Decimal(str(total)).quantize(Decimal('0.01'))),
        'categories': CashCategorySerializer(cats, many=True).data,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def cash_categories_view(request):
    """
    GET  /api/cash/categories/ — all active cash pots plus their total.
    POST /api/cash/categories/ — { name, amount, notes?, date? }

    The response always carries the recomputed total so the client never has to add the
    pots up itself and drift out of sync (spec §64).
    """
    if request.method == 'GET':
        return Response(_cash_payload(request.user))

    serializer = CashCategorySerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    name = serializer.validated_data['name']
    if CashCategory.objects.filter(user=request.user, is_active=True, name__iexact=name).exists():
        return Response({'error': f'You already have a cash category called "{name}".',
                         'code': 'DUPLICATE_NAME'}, status=status.HTTP_400_BAD_REQUEST)
    serializer.save(user=request.user)
    return Response(_cash_payload(request.user), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def cash_category_detail_view(request, pk):
    """GET / PATCH / DELETE one cash pot. Delete is a soft delete so the row's history
    survives, and the unique-name constraint only covers active rows."""
    cat = CashCategory.objects.filter(user=request.user, id=pk, is_active=True).first()
    if not cat:
        return Response({'error': 'Cash category not found', 'code': 'NOT_FOUND'},
                        status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(CashCategorySerializer(cat).data)

    if request.method == 'DELETE':
        cat.is_active = False
        cat.save(update_fields=['is_active', 'updated_at'])
        return Response(_cash_payload(request.user))

    serializer = CashCategorySerializer(cat, data=request.data, partial=request.method == 'PATCH')
    serializer.is_valid(raise_exception=True)
    new_name = serializer.validated_data.get('name')
    if new_name and CashCategory.objects.filter(
            user=request.user, is_active=True, name__iexact=new_name).exclude(id=cat.id).exists():
        return Response({'error': f'You already have a cash category called "{new_name}".',
                         'code': 'DUPLICATE_NAME'}, status=status.HTTP_400_BAD_REQUEST)
    serializer.save()
    return Response(_cash_payload(request.user))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def transaction_source_sms_view(request, pk):
    """
    GET /api/transactions/<pk>/source-sms/ — the bank SMS this transaction was parsed from.

    There is no foreign key from Transaction back to SMSMessage; the link is the
    ``sms_hash``, which is derived from sender + body + amount. So candidates are narrowed
    by user and a date window around the transaction, then matched by recomputing the hash.
    Both the current and the legacy (timestamped) hash format are tried, because rows
    created before the format changed still carry the old one.
    """
    from datetime import timedelta

    from sms_parser.models import SMSMessage
    from sms_parser.transaction_creator import generate_sms_hash

    txn = Transaction.objects.filter(user=request.user, id=pk).first()
    if not txn:
        return Response({'error': 'Transaction not found', 'code': 'NOT_FOUND'},
                        status=status.HTTP_404_NOT_FOUND)

    # The explicit link, set at creation for anything parsed since the FK was added.
    if txn.source_sms_id:
        sms = txn.source_sms
        return Response({
            'available': True,
            'sender': sms.sender,
            'message': sms.message_body,
            'received_at': sms.received_at.isoformat() if sms.received_at else None,
        })

    if not txn.sms_hash:
        return Response({
            'available': False,
            'reason': 'manual',
            'message': 'This transaction was added manually, not from an SMS.',
        })

    # Older rows predate the link. Fall back to the hash — narrowing by a date window,
    # then trying the amount in both the quantised and unquantised forms, because the
    # parser hashed the amount BEFORE the database rounded it to two places.
    window_start = txn.date - timedelta(days=3)
    window_end = txn.date + timedelta(days=3)
    amounts = {txn.amount, txn.amount.normalize()}

    for sms in SMSMessage.objects.filter(
        user=request.user, received_at__gte=window_start, received_at__lte=window_end,
    ).order_by('-received_at'):
        for amount in amounts:
            current = generate_sms_hash(sms.sender, sms.message_body, sms.received_at, amount)
            legacy = _legacy_sms_hash(sms.sender, sms.message_body, sms.received_at, amount)
            if txn.sms_hash in (current, legacy):
                return Response({
                    'available': True,
                    'sender': sms.sender,
                    'message': sms.message_body,
                    'received_at': sms.received_at.isoformat() if sms.received_at else None,
                })

    return Response({
        'available': False,
        'reason': 'not_found',
        'message': 'The original SMS is no longer linked to this transaction.',
    })


def _legacy_sms_hash(sender, body, received_at, amount):
    """The hash format used before the timestamp was dropped from the key."""
    import hashlib
    unique = f'{sender}|{body}|{received_at.isoformat()}|{amount}'
    return hashlib.sha256(unique.encode('utf-8')).hexdigest()
