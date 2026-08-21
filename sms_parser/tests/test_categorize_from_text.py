"""
Tests for description -> category mapping (categorize_from_text).

This powers three paths that must agree: the notification/inline "add a note"
edit, Splitwise imports, and SMS merchant categorisation.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from transaction.models import Category
from sms_parser.transaction_creator import categorize_from_text, global_category


class CategorizeFromTextTest(TestCase):

    def assertCategory(self, text, expected):
        cat = categorize_from_text(text)
        self.assertIsNotNone(cat, f'{text!r} matched nothing (expected {expected})')
        self.assertEqual(cat.name, expected, f'{text!r} -> {cat.name} (expected {expected})')

    # ---- regression: substring matching used to mis-categorise these ----
    def test_no_substring_false_positives(self):
        """Keywords match on word boundaries, not as bare substrings."""
        for text in [
            'Coca Cola',            # contains "ola"  -> was Transportation
            'Chocolate for kids',   # contains "ola"  -> was Transportation
            'Motorola earphones',   # contains "ola"  -> was Transportation
            'Bill Gates donation',  # contains "bill" -> was Bills & Utilities
            'Gossip magazine',      # contains "sip"  -> was Investment
            'Metropolitan museum',  # contains "metro"-> was Transportation
        ]:
            self.assertIsNone(categorize_from_text(text), f'{text!r} should not match any category')

    def test_groceries_vs_eating_out(self):
        for t in ['DMart weekly shop', 'BigBasket order', 'Zepto milk', 'vegetables and fruits']:
            self.assertCategory(t, 'Groceries')
        for t in ['Dinner at Toit', 'Swiggy order', 'Zomato lunch', 'coffee with team']:
            self.assertCategory(t, 'Food & Dining')

    def test_travel_beats_transportation(self):
        self.assertCategory('Flight to Goa', 'Travel')
        self.assertCategory('IRCTC booking', 'Travel')
        self.assertCategory('Uber to office', 'Transportation')
        self.assertCategory('petrol refill', 'Transportation')

    def test_fixed_commitments(self):
        self.assertCategory('Rent for August', 'Rent')
        self.assertCategory('HDFC home loan EMI', 'EMI')
        self.assertCategory('LIC insurance premium', 'Insurance')

    def test_common_categories(self):
        self.assertCategory('Electricity bill', 'Bills & Utilities')
        self.assertCategory('Chemist - medicines', 'Healthcare')
        self.assertCategory('Netflix subscription', 'Entertainment')
        self.assertCategory('Myntra order', 'Shopping')
        self.assertCategory('SIP in mutual fund', 'Investment')
        self.assertCategory('School fees', 'Education')

    def test_case_insensitive(self):
        for text in ['SWIGGY ORDER', 'swiggy order', 'Swiggy Order']:
            self.assertCategory(text, 'Food & Dining')

    def test_empty_text_matches_nothing(self):
        self.assertIsNone(categorize_from_text(''))
        self.assertIsNone(categorize_from_text(None))

    # ---- categories resolved must be the SHARED (global) ones ----
    def test_resolves_global_category_not_a_private_one(self):
        """A user's private category of the same name must never be reused — the
        owner is the only one who can see it, so it would look uncategorised."""
        user = User.objects.create_user('cat_priv', password='x')
        private = Category.objects.create(name='Groceries', is_expense=True, user=user)
        cat = categorize_from_text('DMart weekly shop')
        self.assertNotEqual(cat.id, private.id)
        self.assertIsNone(cat.user_id)

    def test_global_category_is_reused_not_duplicated(self):
        a = global_category('Groceries', '🛒')
        b = global_category('groceries', '🛒')   # case-insensitive lookup
        self.assertEqual(a.id, b.id)
