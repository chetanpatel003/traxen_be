"""
Manually maintained cash.

Traxen cannot observe physical cash — no SMS reports it — so this is the one balance the
user owns outright. A CashCategory is a named pot the user keeps ("Education Cash",
"Travel Cash") with an amount they set and correct themselves.

Deliberately NOT an Account: cash pots are not transaction sources, nothing posts to them,
and their total must never be derived from transactions. Keeping them in their own model
is what stops the SMS pipeline, balance mutation and analytics from ever touching them.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import models


class CashCategory(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='cash_categories')
    name = models.CharField(max_length=60)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    notes = models.TextField(blank=True, default='')
    # The date the user is describing ("as of"), not a system timestamp — they may be
    # recording cash they counted yesterday.
    date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Cash Category'
        verbose_name_plural = 'Cash Categories'
        ordering = ['-updated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'name'],
                condition=models.Q(is_active=True),
                name='uniq_active_cash_category_per_user',
            ),
        ]

    def __str__(self):
        return f'{self.name} — {self.amount}'
