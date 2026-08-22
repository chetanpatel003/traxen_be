from decimal import Decimal

from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class UserProfile(models.Model):
    """
    Extended user profile with sync tracking and preferences
    """
    OCCUPATION_CHOICES = [
        ('salaried', 'Salaried Professional'),
        ('self_employed', 'Self Employed'),
        ('business', 'Business Owner'),
        ('student', 'Student'),
        ('retired', 'Retired'),
        ('other', 'Other'),
    ]
    
    INCOME_CHOICES = [
        ('0-3', '₹0 - ₹3 Lakhs'),
        ('3-5', '₹3 - ₹5 Lakhs'),
        ('5-10', '₹5 - ₹10 Lakhs'),
        ('10-20', '₹10 - ₹20 Lakhs'),
        ('20-50', '₹20 - ₹50 Lakhs'),
        ('50+', '₹50+ Lakhs'),
    ]
    
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    
    # Contact Information
    phone_number = models.CharField(max_length=15, blank=True, help_text="User's phone number for SMS sync")
    email_verified = models.BooleanField(default=False)
    phone_verified = models.BooleanField(default=False)
    phone_verified_at = models.DateTimeField(null=True, blank=True, help_text="Timestamp when phone was verified via OTP")

    # Authentication provider — how the user signs in.
    auth_provider = models.CharField(
        max_length=20, default='phone',
        help_text="How the user authenticates: 'phone' (Twilio OTP) or 'google'",
    )
    google_sub = models.CharField(
        max_length=255, null=True, blank=True, unique=True, db_index=True,
        help_text="Google account subject id (stable, unique) for Google Sign-In users",
    )
    profile_picture = models.URLField(
        blank=True, default='', help_text="Avatar URL (e.g. from the Google account)",
    )

    # Splitwise integration (OAuth2). We persist ONLY the connection credential here;
    # all Splitwise data (friends/groups/expenses/balances) is fetched live per request.
    splitwise_access_token = models.CharField(max_length=255, blank=True, default='')
    splitwise_user_id = models.IntegerField(null=True, blank=True, help_text="The user's Splitwise account id")
    splitwise_last_sync = models.DateTimeField(null=True, blank=True, help_text="Last time incoming Splitwise expenses were imported")
    
    # Profile Information
    date_of_birth = models.DateField(null=True, blank=True)
    occupation = models.CharField(max_length=50, choices=OCCUPATION_CHOICES, blank=True)
    annual_income = models.CharField(max_length=20, choices=INCOME_CHOICES, blank=True)
    
    # Profile Completion
    profile_completed = models.BooleanField(default=False)
    
    # Gamification Fields
    streak_count = models.IntegerField(
        default=1,
        help_text="Current daily check-in streak"
    )
    longest_streak = models.IntegerField(
        default=1,
        help_text="Longest streak achieved"
    )
    coins = models.IntegerField(
        default=100,
        help_text="Virtual currency for gamification"
    )
    diamonds = models.IntegerField(
        default=10,
        help_text="Premium currency for gamification"
    )
    last_check_in = models.DateField(
        null=True,
        blank=True,
        help_text="Last date user checked in"
    )
    total_check_ins = models.IntegerField(
        default=0,
        help_text="Total number of check-ins"
    )
    
    # Financial Health
    financial_health_score = models.IntegerField(
        default=50,
        help_text="Score from 0-100 indicating financial health"
    )
    last_health_calculation = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When health score was last calculated"
    )

    # Emergency Fund (drives the Emergency Fund component of the health score)
    emergency_fund_target = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="User's emergency-fund savings target (INR). Null means not configured."
    )
    emergency_fund_current = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Amount currently set aside as emergency fund (INR)."
    )
    
    # SMS Sync Settings
    last_synced_at = models.DateTimeField(null=True, blank=True, help_text="Last time transactions were synced from SMS")
    sync_enabled = models.BooleanField(default=True, help_text="Whether SMS sync is enabled for this user")
    
    # Initial SMS Sync Tracking
    initial_sync_completed = models.BooleanField(default=False, help_text="Whether the initial 30-day SMS sync has been completed")
    initial_sync_timestamp = models.DateTimeField(null=True, blank=True, help_text="Timestamp when initial sync was completed")
    initial_sync_transaction_count = models.IntegerField(default=0, help_text="Number of transactions imported during initial sync")
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} Profile"

    def update_last_sync(self):
        """Update the last sync timestamp to now"""
        self.last_synced_at = timezone.now()
        self.save()

    def get_sync_from_date(self):
        """Get the date from which to sync transactions"""
        if self.last_synced_at:
            return self.last_synced_at
        # If never synced, sync from 30 days ago
        return timezone.now() - timezone.timedelta(days=30)

    class Meta:
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'


class CheckIn(models.Model):
    """
    Daily check-in tracking for streak gamification
    """
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='check_ins'
    )
    date = models.DateField(
        help_text="Date of check-in"
    )
    coins_earned = models.IntegerField(
        default=10,
        help_text="Coins earned from this check-in"
    )
    streak_at_checkin = models.IntegerField(
        default=1,
        help_text="Streak count at time of check-in"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        unique_together = ['user', 'date']
        ordering = ['-date']
        verbose_name = 'Check-In'
        verbose_name_plural = 'Check-Ins'
        indexes = [
            models.Index(fields=['user', '-date']),
        ]
    
    def __str__(self):
        return f"{self.user.username} - {self.date}"


class Bank(models.Model):
    """
    Bank information for user accounts
    """
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, blank=True)
    icon = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name = 'Bank'
        verbose_name_plural = 'Banks'
        ordering = ['name']


class UserBank(models.Model):
    """
    Many-to-many relationship between users and banks
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='user_banks')
    bank = models.ForeignKey(Bank, on_delete=models.CASCADE, related_name='bank_users')
    added_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        unique_together = ['user', 'bank']
        verbose_name = 'User Bank'
        verbose_name_plural = 'User Banks'
    
    def __str__(self):
        return f"{self.user.username} - {self.bank.name}"


class AccountType(models.Model):
    name = models.CharField(max_length=50)  # e.g., Bank, Cash, Credit Card, UPI
    description = models.TextField(blank=True)
    icon = models.CharField(max_length=100, blank=True)  # Optional UI support
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = 'Account Type'
        verbose_name_plural = 'Account Types'


class Account(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='accounts', null=True)
    type = models.ForeignKey(AccountType, on_delete=models.PROTECT, related_name='accounts', null=True)
    name = models.CharField(max_length=100)  # e.g., SBI Main, Wallet
    current_balance = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    is_active = models.BooleanField(default=True)
    auto_income = models.BooleanField(default=False)
    auto_expense = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} - {self.user.username}"

    class Meta:
        unique_together = ['user', 'name']
        verbose_name = 'Account'
        verbose_name_plural = 'Accounts'

# Import goal models so Django registers them in the 'account' app
from .goal_models import Goal, GoalContribution  # noqa: E402, F401
from .cash_models import CashCategory  # noqa: E402, F401

