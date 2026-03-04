from django.db import models
from django.contrib.auth.models import User
from transaction.models import Merchant, Category


class SMSMessage(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sms_messages')
    sender = models.CharField(max_length=50)
    message_body = models.TextField()
    received_at = models.DateTimeField()
    processed = models.BooleanField(default=False)
    transaction_created = models.BooleanField(default=False)
    error_message = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.sender} - {self.received_at}"

    class Meta:
        ordering = ['-received_at']
        verbose_name = 'SMS Message'
        verbose_name_plural = 'SMS Messages'


class PendingTransaction(models.Model):
    """
    Transactions awaiting user review before being saved as actual transactions.
    Created by the SMS parser when confidence is below auto-approval threshold.
    """
    STATUS_CHOICES = (
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('edited', 'Edited and Approved'),
    )
    
    PARSER_CHOICES = (
        ('rule-based', 'Rule-based Parser'),
        ('llm', 'LLM Parser'),
        ('hybrid', 'Hybrid Parser'),
    )
    
    TRANSACTION_TYPE_CHOICES = (
        ('expense', 'Expense'),
        ('income', 'Income'),
    )
    
    # Foreign Keys
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='pending_transactions',
        help_text="User who owns this pending transaction"
    )
    sms_message = models.ForeignKey(
        SMSMessage,
        on_delete=models.CASCADE,
        related_name='pending_transactions',
        help_text="Original SMS message that was parsed"
    )
    merchant = models.ForeignKey(
        Merchant,
        on_delete=models.SET_NULL,
        related_name='pending_transactions',
        null=True,
        blank=True,
        help_text="Matched merchant (if found)"
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        related_name='pending_transactions',
        null=True,
        blank=True,
        help_text="Predicted category"
    )
    
    # Parsed Transaction Data
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Transaction amount"
    )
    merchant_raw = models.CharField(
        max_length=200,
        blank=True,
        help_text="Raw merchant name extracted from SMS"
    )
    transaction_type = models.CharField(
        max_length=10,
        choices=TRANSACTION_TYPE_CHOICES,
        default='expense',
        help_text="Type of transaction"
    )
    date = models.DateTimeField(
        help_text="Transaction date/time"
    )
    description = models.TextField(
        blank=True,
        help_text="Additional transaction details"
    )
    
    # Confidence Scores
    overall_confidence = models.FloatField(
        default=0.0,
        help_text="Overall parsing confidence (0.0 to 1.0)"
    )
    amount_confidence = models.FloatField(
        default=0.0,
        help_text="Confidence in amount extraction (0.0 to 1.0)"
    )
    merchant_confidence = models.FloatField(
        default=0.0,
        help_text="Confidence in merchant identification (0.0 to 1.0)"
    )
    category_confidence = models.FloatField(
        default=0.0,
        help_text="Confidence in category prediction (0.0 to 1.0)"
    )
    
    # Metadata
    parser_used = models.CharField(
        max_length=20,
        choices=PARSER_CHOICES,
        default='hybrid',
        help_text="Parser that processed this SMS"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        help_text="Current status of this pending transaction"
    )
    
    # User Actions
    user_verified = models.BooleanField(
        default=False,
        help_text="Whether user has verified this transaction"
    )
    user_corrections = models.JSONField(
        null=True,
        blank=True,
        help_text="JSON object containing user corrections"
    )
    
    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        help_text="When this pending transaction was created"
    )
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When user reviewed this transaction"
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="Last update timestamp"
    )
    
    def __str__(self):
        merchant_str = self.merchant.display_name if self.merchant else self.merchant_raw or "Unknown"
        return f"{self.transaction_type} - ₹{self.amount} - {merchant_str} ({self.status})"
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Pending Transaction'
        verbose_name_plural = 'Pending Transactions'
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['created_at']),
            models.Index(fields=['user', '-created_at']),
        ]
    
    def get_confidence_color(self):
        """Return color indicator based on overall confidence"""
        if self.overall_confidence >= 0.8:
            return 'green'
        elif self.overall_confidence >= 0.5:
            return 'orange'
        else:
            return 'red'
    
    def should_auto_approve(self, threshold=0.85):
        """Check if this transaction should be auto-approved"""
        return self.overall_confidence >= threshold


class ParsingAnalytics(models.Model):
    """
    Track SMS parsing performance and statistics on a daily basis per user.
    Used to provide insights into parsing accuracy and system performance.
    """
    # Foreign Keys
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='parsing_analytics',
        help_text="User whose parsing statistics are tracked"
    )
    
    # Date tracking
    date = models.DateField(
        db_index=True,
        help_text="Date for which statistics are aggregated"
    )
    
    # SMS Processing Statistics
    total_sms = models.IntegerField(
        default=0,
        help_text="Total SMS messages processed on this date"
    )
    successful_parses = models.IntegerField(
        default=0,
        help_text="Number of successfully parsed SMS messages"
    )
    failed_parses = models.IntegerField(
        default=0,
        help_text="Number of failed parsing attempts"
    )
    
    # Parser Breakdown
    rule_based_count = models.IntegerField(
        default=0,
        help_text="Number of transactions parsed using rule-based parser"
    )
    llm_count = models.IntegerField(
        default=0,
        help_text="Number of transactions parsed using LLM parser"
    )
    hybrid_count = models.IntegerField(
        default=0,
        help_text="Number of transactions parsed using hybrid parser"
    )
    
    # Confidence Tracking
    avg_confidence = models.FloatField(
        default=0.0,
        help_text="Average confidence score for all parsed transactions (0.0 to 1.0)"
    )
    total_amount_parsed = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Total transaction amount parsed on this date"
    )
    
    # Auto-approval Statistics
    auto_approved_count = models.IntegerField(
        default=0,
        help_text="Number of transactions auto-approved (high confidence)"
    )
    pending_review_count = models.IntegerField(
        default=0,
        help_text="Number of transactions requiring user review"
    )
    
    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When this analytics record was created"
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="Last update timestamp"
    )
    
    def __str__(self):
        return f"{self.user.username} - {self.date} - {self.total_sms} SMS"
    
    class Meta:
        verbose_name = 'Parsing Analytics'
        verbose_name_plural = 'Parsing Analytics'
        unique_together = ['user', 'date']
        ordering = ['-date']
        indexes = [
            models.Index(fields=['user', 'date']),
            models.Index(fields=['date']),
        ]
    
    def get_success_rate(self):
        """Calculate parsing success rate as percentage"""
        if self.total_sms == 0:
            return 0.0
        return (self.successful_parses / self.total_sms) * 100
    
    def get_parser_breakdown(self):
        """Return parser usage breakdown as percentages"""
        total = self.rule_based_count + self.llm_count + self.hybrid_count
        if total == 0:
            return {
                'rule_based': 0,
                'llm': 0,
                'hybrid': 0
            }
        return {
            'rule_based': (self.rule_based_count / total) * 100,
            'llm': (self.llm_count / total) * 100,
            'hybrid': (self.hybrid_count / total) * 100
        }
