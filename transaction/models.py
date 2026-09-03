from decimal import Decimal

from django.db import models
from django.db.utils import NotSupportedError
from django.contrib.auth.models import User
from account.models import Account


class Category(models.Model):
    # Owner of a user-created category. NULL = global/system category visible to
    # everyone. A non-null user means the category is private to that user only.
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='categories',
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    icon = models.CharField(max_length=100, blank=True)
    is_expense = models.BooleanField(default=True)  # False means income category
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = 'Category'
        verbose_name_plural = 'Categories'


class Merchant(models.Model):
    """
    Represents a merchant/vendor where transactions occur.
    Stores normalized merchant information for better categorization and analytics.
    """
    name = models.CharField(
        max_length=200,
        unique=True,
        db_index=True,
        help_text="Normalized merchant name (lowercase, trimmed)"
    )
    display_name = models.CharField(
        max_length=200,
        blank=True,
        help_text="User-friendly display name"
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        related_name='merchants',
        null=True,
        blank=True,
        help_text="Default category for this merchant"
    )
    icon = models.CharField(
        max_length=100,
        blank=True,
        help_text="Emoji or icon identifier"
    )
    logo_url = models.URLField(
        blank=True,
        help_text="URL to merchant logo"
    )
    website = models.URLField(
        blank=True,
        help_text="Merchant website"
    )
    is_verified = models.BooleanField(
        default=False,
        help_text="Whether this merchant is verified/curated"
    )
    transaction_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of transactions with this merchant"
    )
    aliases = models.JSONField(
        default=list,
        blank=True,
        help_text="Alternative names/spellings for this merchant"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.display_name or self.name

    class Meta:
        verbose_name = 'Merchant'
        verbose_name_plural = 'Merchants'
        ordering = ['name']
        indexes = [
            models.Index(fields=['name']),
            models.Index(fields=['category']),
        ]

    @classmethod
    def normalize_name(cls, name):
        """Normalize merchant name for consistent matching"""
        if not name:
            return ""
        return name.lower().strip()

    @classmethod
    def get_or_create_merchant(cls, raw_name, category=None):
        """
        Get or create a merchant from a raw name.
        Handles normalization and alias matching.
        """
        if not raw_name:
            return None
        
        normalized = cls.normalize_name(raw_name)
        
        # Try exact match first
        merchant = cls.objects.filter(name=normalized).first()
        if merchant:
            merchant.transaction_count += 1
            merchant.save(update_fields=['transaction_count', 'updated_at'])
            return merchant
        
        # Try alias match.
        #
        # `aliases__contains` is a JSONField containment lookup that PostgreSQL supports
        # and SQLite does not, so on the dev/test database this raised NotSupportedError
        # and took the whole request with it — which is why no local test could exercise
        # any code path that resolves a merchant. Fall back to an in-Python scan there:
        # slower, but it only ever runs on the small dev dataset.
        try:
            merchant = cls.objects.filter(aliases__contains=[normalized]).first()
        except NotSupportedError:
            merchant = next(
                (m for m in cls.objects.exclude(aliases=[]).only('id', 'aliases',
                                                                 'transaction_count')
                 if normalized in (m.aliases or [])),
                None,
            )
        if merchant:
            merchant.transaction_count += 1
            merchant.save(update_fields=['transaction_count', 'updated_at'])
            return merchant
        
        # Create new merchant
        display_name = raw_name.strip()
        # Title case for display name
        if display_name and len(display_name) > 2:
            display_name = ' '.join(word.capitalize() for word in display_name.split())
        
        merchant = cls.objects.create(
            name=normalized,
            display_name=display_name,
            category=category,
            transaction_count=1
        )
        return merchant

    def add_alias(self, alias):
        """Add an alias for this merchant"""
        normalized_alias = self.normalize_name(alias)
        if normalized_alias and normalized_alias not in self.aliases:
            self.aliases.append(normalized_alias)
            self.save(update_fields=['aliases', 'updated_at'])


class Transaction(models.Model):
    TRANSACTION_TYPES = (
        ('expense', 'Expense'),
        ('income', 'Income'),
    )

    RECURRING_FREQUENCIES = (
        ('daily', 'Daily'),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
        ('yearly', 'Yearly'),
    )

    NEED_OR_WANT_CHOICES = (
        ('need', 'Need'),
        ('want', 'Want'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='transactions', null=True)
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='transactions', null=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='transactions', null=True)
    merchant = models.ForeignKey(
        Merchant,
        on_delete=models.SET_NULL,
        related_name='transactions',
        null=True,
        blank=True,
        help_text="Merchant/vendor for this transaction"
    )
    merchant_raw = models.CharField(
        max_length=200,
        blank=True,
        help_text="Original merchant name from SMS (for reference)"
    )
    transaction_type = models.CharField(max_length=10, choices=TRANSACTION_TYPES)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    description = models.TextField(blank=True)
    date = models.DateTimeField()
    
    # Recurring transaction fields
    is_recurring = models.BooleanField(default=False)
    recurring_frequency = models.CharField(max_length=10, choices=RECURRING_FREQUENCIES, null=True, blank=True)
    recurring_start = models.DateTimeField(null=True, blank=True)
    recurring_end = models.DateTimeField(null=True, blank=True)
    
    goal = models.ForeignKey(
        'account.Goal',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
        help_text="Goal this transaction contributes to"
    )
    budget_item = models.ForeignKey(
        'transaction.BudgetItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
        help_text="Budget item this expense was explicitly logged against (audit "
                  "link). Budget 'spent' is still derived from category + period so "
                  "SMS-parsed transactions count automatically."
    )

    # Additional metadata
    is_auto = models.BooleanField(default=False)  # True if automatically created
    is_refund = models.BooleanField(
        default=False,
        help_text="True if this transaction is a refund/reversal. Refunds reduce expense "
                  "in analytics and are never counted as income."
    )
    is_transfer = models.BooleanField(
        default=False,
        help_text="True if this is a transfer between the user's own accounts. Excluded from "
                  "spending/income totals in analytics (authoritative over heuristic detection)."
    )
    sms_hash = models.CharField(max_length=64, null=True, blank=True, db_index=True)  # SMS dedup key — unique PER USER (checked in code), not globally
    # The SMS this was parsed from. Stored explicitly rather than re-derived: the hash
    # cannot be recomputed from a saved transaction, because the parser's amount
    # (Decimal('405')) and the stored one (Decimal('405.00')) stringify differently and
    # therefore hash differently. SET_NULL so pruning old SMS never deletes money records.
    source_sms = models.ForeignKey(
        'sms_parser.SMSMessage', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='transactions',
    )
    # Splitwise link: set when a split is pushed to, or imported from, Splitwise.
    # Used to dedupe imports and to show "already split". Not the Splitwise data itself.
    splitwise_expense_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    user_share_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text=(
            "What this transaction actually cost THIS user, when that differs from "
            "`amount`. Set when a transaction is split: pay 5000 and share 4000 of it "
            "four ways and the user's share is 2000, so budgets should count 2000, not "
            "5000. NULL means not split — the full amount is the user's, which is the "
            "case for almost every transaction. Never write this directly; it is derived "
            "in splitwise.services.split_transaction. Read it via `effective_amount`."
        ),
    )
    need_or_want = models.CharField(max_length=4, choices=NEED_OR_WANT_CHOICES, default='want')  # Defaults to 'want'
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def effective_amount(self):
        """What this transaction cost THIS user: their share if it was split, else the
        full amount. Use this anywhere spend is attributed to the user."""
        return self.amount if self.user_share_amount is None else self.user_share_amount

    def __str__(self):
        merchant_str = self.merchant.display_name if self.merchant else self.merchant_raw or ""
        return f"{self.transaction_type} - {self.amount} - {merchant_str}"

    class Meta:
        ordering = ['-date']
        verbose_name = 'Transaction'
        verbose_name_plural = 'Transactions'
        constraints = [
            # DB-level dedup. Application code checked "does this hash exist?" then
            # inserted, which races: two captures of the same SMS arriving in the same
            # second both saw "no" and both inserted, creating duplicate transactions
            # (and duplicate notifications). Only the database can settle that.
            models.UniqueConstraint(
                fields=['user', 'sms_hash'],
                condition=~models.Q(sms_hash=None) & ~models.Q(sms_hash=''),
                name='uniq_user_sms_hash',
            ),
        ]
        indexes = [
            models.Index(fields=['sms_hash']),
            models.Index(fields=['merchant']),
            # Analytics access patterns: every analytics query is user-scoped over a
            # date range, and most also filter by type or category. These composite
            # indexes cover the on-demand aggregation strategy.
            models.Index(fields=['user', '-date'], name='txn_user_date_idx'),
            models.Index(fields=['user', 'transaction_type', 'date'], name='txn_user_type_date_idx'),
            models.Index(fields=['user', 'category', 'date'], name='txn_user_cat_date_idx'),
            # The account detail screen lists one account over a period. That was the only
            # filter on the transactions endpoint with no composite to sit on — user,
            # category and type each had one — so it fell back to filtering the user's
            # whole history by account_id.
            models.Index(fields=['user', 'account', '-date'], name='txn_user_acct_date_idx'),
        ]


class Tag(models.Model):
    name = models.CharField(max_length=100)


class Budget(models.Model):
    """
    A spending PLAN for a user over a weekly/monthly period.

    Two shapes coexist on the same table:
      * A named multi-item plan (``name`` set, ``category=None``, ``amount`` = the
        sum of its :class:`BudgetItem` planned amounts). This is what the mobile
        Budget feature creates.
      * A legacy single-category cap (``category`` set, ``amount`` = the cap). Still
        supported for the analytics Financial Health Score.

    In BOTH shapes ``amount`` is the period's total planned spend, so the analytics
    budget-adherence component treats a plan as an overall cap without changes.
    Actual spend / remaining / % / status are DERIVED live (see ``budget_utils``),
    never stored, so SMS-parsed transactions update progress automatically.
    """
    PERIOD_CHOICES = (
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
        ('yearly', 'Yearly'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='budgets')
    name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="Display name of the plan, e.g. 'August Monthly Budget'."
    )
    currency = models.CharField(max_length=3, default='INR')
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='budgets',
        null=True,
        blank=True,
        help_text="Legacy single-category scope. Null for multi-item plans (the "
                  "categories live on the BudgetItems)."
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Total planned spend for the period (INR). For plans this is the "
                  "sum of item planned amounts, kept in sync on save."
    )
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES, default='monthly')
    start_date = models.DateField(help_text="Date this budget takes effect.")
    end_date = models.DateField(null=True, blank=True, help_text="Null means open-ended.")
    is_active = models.BooleanField(default=True)
    is_recurring = models.BooleanField(
        default=False,
        help_text="If true, the plan is intended to regenerate for the next period "
                  "on completion (copy items, reset spend)."
    )
    carry_over_enabled = models.BooleanField(
        default=False,
        help_text="Weekly plans: carry unspent funds into the next period."
    )
    carried_over_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'),
        help_text="Amount carried in from the previous period (weekly carry-over)."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Budget'
        verbose_name_plural = 'Budgets'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'category', 'is_active']),
            models.Index(fields=['user', 'is_active', 'start_date']),
        ]

    def __str__(self):
        label = self.name or (self.category.name if self.category else 'Overall')
        return f"{self.user.username} · {label} · ₹{self.amount}/{self.period}"

    def recompute_amount(self):
        """Set ``amount`` to the sum of item planned amounts (for multi-item plans)."""
        total = self.items.aggregate(t=models.Sum('planned_amount'))['t']
        if total is not None:
            self.amount = total.quantize(Decimal('0.01'))
            self.save(update_fields=['amount', 'updated_at'])
        return self.amount


class BudgetItem(models.Model):
    """
    A single planned line inside a :class:`Budget` (e.g. 'Rent ₹20,000').

    Spend against an item is DERIVED from transactions (by category within the
    budget's period), so it stays correct as transactions are added/edited without
    a duplicated stored total.
    """
    RECURRENCE_CHOICES = (
        ('none', "Doesn't repeat"),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
        ('yearly', 'Yearly'),
    )

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name='items')
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='budget_items',
        null=True,
        blank=True,
        help_text="Category this line tracks. Spend is summed from transactions in "
                  "this category within the budget period."
    )
    name = models.CharField(
        max_length=200,
        help_text="Display label, e.g. 'WiFi & Phone Bill'. Defaults to the category name."
    )
    icon = models.CharField(max_length=10, blank=True, default='')
    planned_amount = models.DecimalField(max_digits=12, decimal_places=2)
    due_date = models.DateField(null=True, blank=True, help_text="Optional, useful for fixed bills.")
    is_recurring = models.BooleanField(default=False)
    recurrence = models.CharField(max_length=10, choices=RECURRENCE_CHOICES, default='none')
    is_fixed = models.BooleanField(
        default=False,
        help_text="Fixed (rent/EMI/bills) vs flexible (groceries/eating out). For "
                  "insights/analytics; not user-facing in V1."
    )
    notes = models.TextField(blank=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Budget Item'
        verbose_name_plural = 'Budget Items'
        ordering = ['sort_order', 'id']
        indexes = [
            models.Index(fields=['budget', 'category']),
        ]

    def __str__(self):
        return f"{self.name} · ₹{self.planned_amount}"


class MerchantAlias(models.Model):
    """
    Maps merchant name variations to canonical merchant names.
    Helps normalize different spellings and formats of the same merchant.
    """
    alias = models.CharField(
        max_length=100,
        unique=True,
        db_index=True,
        help_text="Merchant name variation (normalized lowercase)"
    )
    canonical_merchant = models.ForeignKey(
        Merchant,
        on_delete=models.CASCADE,
        related_name='alias_mappings',
        help_text="The canonical merchant this alias maps to"
    )
    confidence = models.FloatField(
        default=1.0,
        help_text="Confidence level of this alias mapping (0.0 to 1.0)"
    )
    user_confirmed = models.BooleanField(
        default=False,
        help_text="Whether this alias was confirmed by a user"
    )
    usage_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of times this alias has been used"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.alias} → {self.canonical_merchant.display_name}"

    class Meta:
        verbose_name = 'Merchant Alias'
        verbose_name_plural = 'Merchant Aliases'
        indexes = [
            models.Index(fields=['alias']),
            models.Index(fields=['canonical_merchant']),
        ]

    @classmethod
    def find_canonical_merchant(cls, merchant_name: str):
        """
        Find the canonical merchant for a given name or alias.
        
        Args:
            merchant_name: Raw merchant name to look up
            
        Returns:
            Merchant object if found, None otherwise
        """
        if not merchant_name:
            return None
        
        # Normalize the name for lookup
        normalized = Merchant.normalize_name(merchant_name)
        
        # Try to find an alias
        alias = cls.objects.filter(alias=normalized).first()
        if alias:
            # Increment usage count
            alias.usage_count += 1
            alias.save(update_fields=['usage_count', 'updated_at'])
            return alias.canonical_merchant
        
        return None

    @classmethod
    def create_alias(cls, alias_name: str, canonical_merchant, 
                    confidence: float = 1.0, user_confirmed: bool = False):
        """
        Create or update an alias mapping.
        
        Args:
            alias_name: The alias/variation name
            canonical_merchant: The canonical Merchant object
            confidence: Confidence score (0.0 to 1.0)
            user_confirmed: Whether this was confirmed by a user
            
        Returns:
            MerchantAlias object
        """
        if not alias_name or not canonical_merchant:
            return None
        
        normalized = Merchant.normalize_name(alias_name)
        
        alias, created = cls.objects.update_or_create(
            alias=normalized,
            defaults={
                'canonical_merchant': canonical_merchant,
                'confidence': confidence,
                'user_confirmed': user_confirmed,
            }
        )
        
        if not created and user_confirmed:
            # If user confirmed, update the confirmation status
            alias.user_confirmed = True
            alias.confidence = max(alias.confidence, confidence)
            alias.save(update_fields=['user_confirmed', 'confidence', 'updated_at'])
        
        return alias


class MerchantCategoryMap(models.Model):
    """
    Maps merchants to categories for auto-categorization of SMS transactions.
    User-specific mappings take precedence over global mappings.
    When a user manually categorizes a transaction, this mapping is updated.
    """
    user = models.ForeignKey(
        User, 
        on_delete=models.CASCADE, 
        related_name='merchant_mappings',
        null=True,
        blank=True,
        help_text="If null, this is a global/default mapping"
    )
    merchant = models.ForeignKey(
        Merchant,
        on_delete=models.CASCADE,
        related_name='category_mappings',
        null=True,
        blank=True,
        help_text="The merchant being mapped"
    )
    category = models.ForeignKey(
        Category, 
        on_delete=models.CASCADE, 
        related_name='merchant_mappings'
    )
    confidence_score = models.FloatField(
        default=1.0,
        help_text="Confidence level: 1.0 for user-set, lower for auto-detected"
    )
    usage_count = models.PositiveIntegerField(
        default=1,
        help_text="Number of times this mapping has been used"
    )
    is_user_defined = models.BooleanField(
        default=False,
        help_text="True if user explicitly set this mapping"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        user_str = self.user.username if self.user else "Global"
        return f"{self.merchant.display_name} → {self.category.name} ({user_str})"

    class Meta:
        verbose_name = 'Merchant Category Map'
        verbose_name_plural = 'Merchant Category Maps'
        unique_together = ['user', 'merchant']
        indexes = [
            models.Index(fields=['merchant']),
            models.Index(fields=['user', 'merchant']),
        ]

    @classmethod
    def get_category_for_merchant(cls, merchant, user=None):
        """
        Get the best category for a merchant.
        Priority: User-specific mapping > Global mapping > Merchant default > None
        """
        if not merchant:
            return None
        
        # If merchant is a string, get or create the Merchant object
        if isinstance(merchant, str):
            merchant_obj = Merchant.get_or_create_merchant(merchant)
            if not merchant_obj:
                return None
        else:
            merchant_obj = merchant
        
        # First, try user-specific mapping
        if user:
            user_mapping = cls.objects.filter(
                user=user, 
                merchant=merchant_obj
            ).first()
            if user_mapping:
                user_mapping.usage_count += 1
                user_mapping.save(update_fields=['usage_count', 'updated_at'])
                return user_mapping.category
        
        # Fall back to global mapping
        global_mapping = cls.objects.filter(
            user__isnull=True, 
            merchant=merchant_obj
        ).first()
        if global_mapping:
            global_mapping.usage_count += 1
            global_mapping.save(update_fields=['usage_count', 'updated_at'])
            return global_mapping.category
        
        # Fall back to merchant's default category
        if merchant_obj.category:
            return merchant_obj.category
        
        return None

    @classmethod
    def update_or_create_mapping(cls, merchant, category, user=None, is_user_defined=True):
        """
        Create or update a merchant-category mapping.
        User-defined mappings always override existing ones.
        Also updates the merchant's default category if it's a global mapping.
        """
        if not merchant or not category:
            return None
        
        # If merchant is a string, get or create the Merchant object
        if isinstance(merchant, str):
            merchant_obj = Merchant.get_or_create_merchant(merchant, category)
            if not merchant_obj:
                return None
        else:
            merchant_obj = merchant
        
        mapping, created = cls.objects.update_or_create(
            user=user,
            merchant=merchant_obj,
            defaults={
                'category': category,
                'is_user_defined': is_user_defined,
                'confidence_score': 1.0 if is_user_defined else 0.8,
            }
        )
        
        if not created:
            mapping.usage_count += 1
            mapping.save(update_fields=['usage_count', 'updated_at'])
        
        # Update merchant's default category if this is a global mapping
        if user is None and is_user_defined:
            merchant_obj.category = category
            merchant_obj.save(update_fields=['category', 'updated_at'])
        
        return mapping


class UserMerchantMapping(models.Model):
    """
    User-specific merchant corrections for learning system.
    Stores user edits to improve future parsing accuracy.
    After 3+ confirmations, mappings are auto-applied without review.
    """
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='merchant_learning_mappings',
        help_text="User who made this correction"
    )
    sms_sender = models.CharField(
        max_length=50,
        db_index=True,
        help_text="SMS sender identifier (e.g., bank code)"
    )
    original_merchant = models.CharField(
        max_length=200,
        help_text="Original merchant name from SMS"
    )
    corrected_merchant = models.ForeignKey(
        Merchant,
        on_delete=models.CASCADE,
        related_name='user_corrections',
        help_text="User's corrected merchant"
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name='user_merchant_corrections',
        help_text="User's preferred category for this merchant"
    )
    confirmation_count = models.PositiveIntegerField(
        default=1,
        help_text="Number of times user confirmed this mapping"
    )
    auto_apply = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Auto-apply after 3+ confirmations"
    )
    last_confirmed = models.DateTimeField(
        auto_now=True,
        help_text="Last time user confirmed this mapping"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When this mapping was first created"
    )

    def __str__(self):
        return f"{self.user.username}: {self.original_merchant} → {self.corrected_merchant.display_name}"

    class Meta:
        verbose_name = 'User Merchant Mapping'
        verbose_name_plural = 'User Merchant Mappings'
        unique_together = ['user', 'sms_sender', 'original_merchant']
        indexes = [
            models.Index(fields=['user', 'sms_sender']),
            models.Index(fields=['auto_apply']),
            models.Index(fields=['user', 'sms_sender', 'original_merchant']),
        ]

    def increment_confirmation(self):
        """Increment confirmation count and enable auto-apply after 3+ confirmations"""
        self.confirmation_count += 1
        if self.confirmation_count >= 3:
            self.auto_apply = True
        self.save(update_fields=['confirmation_count', 'auto_apply', 'last_confirmed'])
