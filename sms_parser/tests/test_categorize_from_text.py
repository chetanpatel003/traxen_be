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


class TruncatedMerchantTest(TestCase):
    """Bank SMS cut the merchant to ~11 characters, which whole-word matching cannot see.

    Before brand-stem matching these all fell through to General Expense — and worse, the
    miss was LEARNED into the global merchant map, so it could never be re-evaluated.
    """

    def assertCategory(self, text, expected):
        cat = categorize_from_text(text)
        self.assertIsNotNone(cat, f'{text!r} matched nothing (expected {expected})')
        self.assertEqual(cat.name, expected, f'{text!r} -> {cat.name} (expected {expected})')

    def test_truncated_brands_resolve(self):
        for text, expected in [
            ('Blink Comme', 'Groceries'),        # Blinkit Commerce
            ('Zomato Cybs', 'Food & Dining'),
            ('Pvr Limited', 'Entertainment'),
            ('Cinepolis R', 'Entertainment'),
            ('Amazonin', 'Shopping'),
            ('1Mg Healthc', 'Healthcare'),
            ('Tata 1Mg He', 'Healthcare'),
            ('Jiohotstar', 'Entertainment'),
        ]:
            self.assertCategory(text, expected)

    def test_brand_stems_are_start_anchored(self):
        """Open-ended stems must still not fire mid-word — that was the original bug."""
        for text in ['Business Park', 'Busy Bee Ltd', 'Motorola', 'Coca Cola',
                     'Bill Gates', 'Gossip magazine']:
            cat = categorize_from_text(text)
            name = cat.name if cat else None
            self.assertNotIn(name, {'Transportation', 'Bills & Utilities', 'Investment'},
                             f'{text!r} wrongly matched {name}')


class EverydayDescriptionTest(TestCase):
    """Real user-typed descriptions that used to fall through to General Expense."""

    def assertCategory(self, text, expected):
        cat = categorize_from_text(text)
        self.assertIsNotNone(cat, f'{text!r} matched nothing (expected {expected})')
        self.assertEqual(cat.name, expected, f'{text!r} -> {cat.name} (expected {expected})')

    def test_food_and_grocery_vocabulary(self):
        for text, expected in [
            ('Pav and cheesecake', 'Food & Dining'),
            ('Chips and bread', 'Groceries'),
            ('Milk and chocolate', 'Groceries'),
            ('Electricity bill home', 'Bills & Utilities'),
            ('Burger for Shahbaz and dev bhai', 'Food & Dining'),
            ('Bus to Indore for anjali', 'Transportation'),
            ('samosa and chai', 'Food & Dining'),
            ('atta rice and dal', 'Groceries'),
        ]:
            self.assertCategory(text, expected)


class HinglishTest(TestCase):
    """Tier-2/3 users describe spend in Hinglish, not English.

    Transliteration is inconsistent (aloo / aaloo / alu, sabzi / sabji / subzi), so the
    common spellings are all listed rather than assuming one.
    """

    def assertCategory(self, text, expected):
        cat = categorize_from_text(text)
        self.assertIsNotNone(cat, f'{text!r} matched nothing (expected {expected})')
        self.assertEqual(cat.name, expected, f'{text!r} -> {cat.name} (expected {expected})')

    def test_a_cooked_dish_outranks_its_raw_ingredients(self):
        """"paratha aaloo" is a meal, not a potato purchase."""
        for text in ['paratha aaloo', 'aloo paratha', 'aaloo parantha', 'chole bhature',
                     'rajma chawal', 'dosa sambhar']:
            self.assertCategory(text, 'Food & Dining')
        for text in ['aaloo pyaz tamatar', 'doodh aur anda', 'sabzi lai', 'atta chawal daal']:
            self.assertCategory(text, 'Groceries')

    def test_spelling_variants_all_resolve(self):
        for text in ['aloo', 'aaloo', 'alu liya']:
            self.assertCategory(text, 'Groceries')
        for text in ['sabzi', 'sabji', 'subzi', 'subji']:
            self.assertCategory(text, 'Groceries')

    def test_bachelor_staples(self):
        for text, expected in [
            ('mess bill', 'Food & Dining'),
            ('nashta kiya', 'Food & Dining'),
            ('chai samosa', 'Food & Dining'),
            ('pg ka kiraya', 'Rent'),
            ('room rent diya', 'Rent'),
            ('hostel fees', 'Rent'),
            ('bijli bill', 'Bills & Utilities'),
            ('light bill bhara', 'Bills & Utilities'),
            ('cylinder liya', 'Bills & Utilities'),
            ('petrol dalwaya', 'Transportation'),
            ('dawai li', 'Healthcare'),
            ('coaching fees', 'Education'),
            ('kapde liye', 'Shopping'),
            ('udhar diya', 'Transfer'),
        ]:
            self.assertCategory(text, expected)

    def test_kiraya_means_both_rent_and_fare(self):
        """A fare paired with a vehicle must beat the bare word."""
        for text in ['rickshaw kiraya', 'auto ka kiraya', 'bus kiraya']:
            self.assertCategory(text, 'Transportation')
        for text in ['ghar ka kiraya', 'makan kiraya', 'kiraya diya']:
            self.assertCategory(text, 'Rent')

    def test_devanagari_matches_despite_matras(self):
        """`\\b` cannot be used on Devanagari — a matra is not a word character."""
        for text, expected in [
            ('आलू प्याज', 'Groceries'),
            ('पराठा खाया', 'Food & Dining'),
            ('दूध लिया', 'Groceries'),
            ('बिजली का बिल', 'Bills & Utilities'),
            ('किराया दिया', 'Rent'),
            ('दवा ली', 'Healthcare'),
            ('कपड़े खरीदे', 'Shopping'),
            ('उधार दिया', 'Transfer'),
        ]:
            self.assertCategory(text, expected)

    def test_devanagari_boundary_rejects_a_different_word(self):
        """दाल (lentils) must not fire on दालचीनी (cinnamon)."""
        import re
        from sms_parser.transaction_creator import _bounded
        self.assertIsNone(re.search(_bounded('दाल'), 'दालचीनी लिया'))
        self.assertIsNotNone(re.search(_bounded('दाल'), 'दालें लीं'))  # inflected form

    def test_bank_boilerplate_is_not_hijacked(self):
        """Hinglish words must not fire on English bank text."""
        for text in ['Auto Debit Mandate', 'Auto Pay ICICI', 'autopay renewal',
                     'Payroll credited', 'Message from bank', 'Copy of statement',
                     'Processing fee charged', 'Late fee levied', 'SEBI registration']:
            cat = categorize_from_text(text)
            self.assertIsNone(cat, f'{text!r} wrongly matched {cat.name if cat else None}')
