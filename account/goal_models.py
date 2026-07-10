from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator
from django.utils import timezone


class Goal(models.Model):
    """
    Financial goals for users to track savings targets
    """
    
    # Icon choices matching the UI
    ICON_CHOICES = [
        ('🎯', 'Target'),
        ('🏛️', 'Building'),
        ('✈️', 'Airplane'),
        ('💻', 'Laptop'),
        ('🏠', 'House'),
        ('🚗', 'Car'),
        ('📚', 'Books'),
        ('💍', 'Ring'),
        ('🏠', 'Home'),
        ('🏆', 'Trophy'),
    ]
    
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('completed', 'Completed'),
        ('paused', 'Paused'),
        ('cancelled', 'Cancelled'),
    ]
    
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='goals')
    name = models.CharField(max_length=200)
    icon = models.CharField(max_length=10, choices=ICON_CHOICES, default='🎯')
    target_amount = models.DecimalField(
        max_digits=12, 
        decimal_places=2,
        validators=[MinValueValidator(0.01)]
    )
    current_amount = models.DecimalField(
        max_digits=12, 
        decimal_places=2, 
        default=0.00,
        validators=[MinValueValidator(0.00)]
    )
    timeline_months = models.IntegerField(
        validators=[MinValueValidator(1)],
        help_text="Target timeline in months"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    
    # Dates
    start_date = models.DateTimeField(default=timezone.now)
    target_date = models.DateTimeField(null=True, blank=True)
    completed_date = models.DateTimeField(null=True, blank=True)
    
    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['target_date']),
        ]
    
    def __str__(self):
        return f"{self.name} - {self.user.username}"
    
    @property
    def progress_percentage(self):
        """Calculate progress percentage"""
        if self.target_amount == 0:
            return 0
        return min(100, (float(self.current_amount) / float(self.target_amount)) * 100)
    
    @property
    def remaining_amount(self):
        """Calculate remaining amount to reach goal"""
        from decimal import Decimal
        current = Decimal(str(self.current_amount))
        return max(Decimal('0'), self.target_amount - current)
    
    @property
    def is_on_track(self):
        """Check if goal is on track based on timeline"""
        if self.status != 'active' or not self.target_date:
            return None
        
        now = timezone.now()
        if now >= self.target_date:
            return self.status == 'completed'
        
        # Calculate expected progress
        total_duration = (self.target_date - self.start_date).total_seconds()
        elapsed_duration = (now - self.start_date).total_seconds()
        
        if total_duration <= 0:
            return None
        
        expected_progress = (elapsed_duration / total_duration) * 100
        actual_progress = self.progress_percentage
        
        # On track if within 10% of expected progress
        return actual_progress >= (expected_progress - 10)
    
    def save(self, *args, **kwargs):
        # Calculate target date if not set
        if not self.target_date and self.timeline_months:
            from dateutil.relativedelta import relativedelta
            self.target_date = self.start_date + relativedelta(months=self.timeline_months)
        
        # Auto-complete if target reached
        if self.current_amount >= self.target_amount and self.status == 'active':
            self.status = 'completed'
            if not self.completed_date:
                self.completed_date = timezone.now()
        
        super().save(*args, **kwargs)


class GoalContribution(models.Model):
    """
    Track individual contributions to goals
    """
    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, related_name='contributions')
    transaction = models.ForeignKey(
        'transaction.Transaction',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='goal_contributions',
        help_text="Transaction that created this contribution"
    )
    amount = models.DecimalField(
        max_digits=12, 
        decimal_places=2,
        validators=[MinValueValidator(0.01)]
    )
    note = models.TextField(blank=True)
    contribution_date = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-contribution_date']
    
    def __str__(self):
        return f"{self.goal.name} - ₹{self.amount}"
    
    def save(self, *args, **kwargs):
        # Update goal's current amount
        is_new = self.pk is None
        super().save(*args, **kwargs)
        
        if is_new:
            self.goal.current_amount += self.amount
            self.goal.save()
