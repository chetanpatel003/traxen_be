"""
Auto-categorisation on transaction edit.

The transaction editor pre-fills the category picker and posts it back on every save.
Treating "a category is present" as "the user chose one" silently disabled
description-based categorisation for every in-app edit.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from api.views import TransactionViewSet
from transaction.models import Category, MerchantCategoryMap, Transaction


class AutoCategorizeOnEditTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('editor', password='x')
        self.general = Category.objects.create(name='General Expense', is_expense=True)
        self.shopping = Category.objects.create(name='Shopping', is_expense=True)
        self.txn = Transaction.objects.create(
            user=self.user, category=self.general, transaction_type='expense',
            amount=Decimal('273.00'), description='Gpay Utilit', merchant_raw='Gpay Utilit',
            date='2026-08-04',
        )

    def patch(self, payload):
        request = self.factory.patch(f'/api/transactions/{self.txn.id}/', payload, format='json')
        force_authenticate(request, user=self.user)
        response = TransactionViewSet.as_view({'patch': 'partial_update'})(request, pk=self.txn.id)
        self.txn.refresh_from_db()
        return response

    def test_description_categorises_when_the_editor_echoes_the_same_category(self):
        """The regression: the editor always sends category_id, unchanged."""
        self.patch({'description': 'Electricity bill home', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'Bills & Utilities')

    def test_description_categorises_when_no_category_is_sent(self):
        """The notification quick-edit path sends description only."""
        self.patch({'description': 'Electricity bill home'})
        self.assertEqual(self.txn.category.name, 'Bills & Utilities')

    def test_a_deliberate_category_change_wins_over_the_description(self):
        """Sending a DIFFERENT category is a real choice and must be respected."""
        self.patch({'description': 'Electricity bill home', 'category_id': self.shopping.id})
        self.assertEqual(self.txn.category.name, 'Shopping')

    def test_editing_the_amount_does_not_undo_an_earlier_correction(self):
        """The editor re-posts the description unchanged; that must not re-derive."""
        self.txn.category = self.shopping
        self.txn.description = 'Amazonin'
        self.txn.save()
        self.patch({'description': 'Amazonin', 'category_id': self.shopping.id,
                    'amount': '500.00'})
        self.assertEqual(self.txn.category.name, 'Shopping')

    def test_a_placeholder_category_is_still_improved_on_an_unrelated_edit(self):
        """'General Expense' means 'we could not tell', so it can only get better."""
        self.txn.description = 'Zomato Cybs'
        self.txn.category = self.general
        self.txn.save()
        self.patch({'description': 'Zomato Cybs', 'category_id': self.general.id,
                    'amount': '450.00'})
        self.assertEqual(self.txn.category.name, 'Food & Dining')

    def test_unmatched_description_leaves_the_category_alone(self):
        # The merchant must be unmatchable too — the categoriser reads description AND
        # merchant, and "Gpay Utilit" now correctly resolves to Bills & Utilities.
        self.txn.merchant_raw = 'Qqq Zzz Ltd'
        self.txn.save()
        self.patch({'description': 'zzz nothing matches zzz', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'General Expense')


class GlobalMappingPoisoningTest(TestCase):
    """A fallback category must never be learned as a global merchant mapping."""

    def setUp(self):
        self.user = User.objects.create_user('learner', password='x')
        Category.objects.create(name='General Expense', is_expense=True)

    def test_placeholder_is_never_learned_globally(self):
        from sms_parser.transaction_creator import get_or_create_category

        category = get_or_create_category('expense', merchant='Totally Unknown Shop',
                                          user=self.user)
        self.assertEqual(category.name, 'General Expense')
        self.assertFalse(
            MerchantCategoryMap.objects.filter(
                merchant__name__iexact='Totally Unknown Shop').exists(),
            'a "we could not tell" fallback was written into the global merchant map',
        )

    def test_a_real_keyword_hit_is_learned(self):
        from sms_parser.transaction_creator import get_or_create_category

        category = get_or_create_category('expense', merchant='Zomato Cybs', user=self.user)
        self.assertEqual(category.name, 'Food & Dining')
        self.assertTrue(
            MerchantCategoryMap.objects.filter(merchant__name__iexact='Zomato Cybs').exists())

    def test_a_poisoned_global_mapping_no_longer_wins(self):
        """Existing bad rows must not keep overriding a good keyword match."""
        from sms_parser.transaction_creator import get_or_create_category

        general = Category.objects.get(name='General Expense')
        MerchantCategoryMap.update_or_create_mapping(
            'Pvr Limited', general, user=None, is_user_defined=False)
        category = get_or_create_category('expense', merchant='Pvr Limited', user=self.user)
        self.assertEqual(category.name, 'Entertainment')

    def test_the_users_own_correction_still_wins(self):
        from sms_parser.transaction_creator import get_or_create_category

        food = Category.objects.create(name='Food & Dining', is_expense=True)
        MerchantCategoryMap.update_or_create_mapping(
            'Amazonin', food, user=self.user, is_user_defined=True)
        category = get_or_create_category('expense', merchant='Amazonin', user=self.user)
        self.assertEqual(category.name, 'Food & Dining')

    def test_a_description_beats_a_global_mapping(self):
        from sms_parser.transaction_creator import get_or_create_category

        shopping = Category.objects.create(name='Shopping', is_expense=True)
        MerchantCategoryMap.update_or_create_mapping(
            'Amazonin', shopping, user=None, is_user_defined=False)
        category = get_or_create_category('expense', merchant='Amazonin', user=self.user,
                                          description='Milk and chocolate')
        self.assertEqual(category.name, 'Groceries')


class ResponseReflectsDerivedCategoryTest(TestCase):
    """The PATCH response must carry the category that was actually saved.

    DRF serialises before the post-update hooks run, so a description-derived category
    was persisted but not returned — the app redrew the row from the stale payload and
    the correction looked like it had failed.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('responder', password='x')
        self.general = Category.objects.create(name='General Expense', is_expense=True)
        self.txn = Transaction.objects.create(
            user=self.user, category=self.general, transaction_type='expense',
            amount=Decimal('405.00'), description='Swish', merchant_raw='Swish',
            date='2026-08-22',
        )

    def test_response_shows_the_derived_category(self):
        request = self.factory.patch(
            f'/api/transactions/{self.txn.id}/',
            {'description': 'Pav and cheesecake', 'category_id': self.general.id},
            format='json')
        force_authenticate(request, user=self.user)
        response = TransactionViewSet.as_view({'patch': 'partial_update'})(
            request, pk=self.txn.id)

        self.txn.refresh_from_db()
        self.assertEqual(self.txn.category.name, 'Food & Dining')       # saved
        category = response.data.get('category')
        name = category.get('name') if isinstance(category, dict) else category
        self.assertEqual(name, 'Food & Dining')                          # and returned


class ResetToDefaultWhenUndeterminedTest(TestCase):
    """Re-describing a transaction must not leave the OLD description's category behind.

    Renaming "icecream" to "football" used to keep Food & Dining, because a non-match
    left the row untouched. A stale label is worse than an honest "General Expense".
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user('renamer', password='x')
        self.general = Category.objects.create(name='General Expense', is_expense=True)
        self.food = Category.objects.create(name='Food & Dining', is_expense=True)
        self.txn = Transaction.objects.create(
            user=self.user, category=self.general, transaction_type='expense',
            amount=Decimal('120.00'), description='Swish', merchant_raw='Swish',
            date='2026-08-22',
        )

    def patch(self, payload):
        request = self.factory.patch(f'/api/transactions/{self.txn.id}/', payload, format='json')
        force_authenticate(request, user=self.user)
        TransactionViewSet.as_view({'patch': 'partial_update'})(request, pk=self.txn.id)
        self.txn.refresh_from_db()

    def test_icecream_then_football(self):
        """The exact sequence reported: icecream -> Food & Dining, football -> Sports."""
        self.patch({'description': 'icecream', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'Food & Dining')
        self.patch({'description': 'football', 'category_id': self.txn.category_id})
        self.assertEqual(self.txn.category.name, 'Sports')

    def test_unmatched_new_description_falls_back_to_default(self):
        self.patch({'description': 'icecream', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'Food & Dining')
        self.patch({'description': 'qqq zzz nothing', 'category_id': self.txn.category_id})
        self.assertEqual(self.txn.category.name, 'General Expense')

    def test_the_merchant_cannot_override_a_new_description(self):
        """merchant_raw 'Swish' matches Food & Dining; the typed word must still win."""
        self.patch({'description': 'football', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'Sports')

    def test_income_falls_back_to_other_income(self):
        Category.objects.create(name='Other Income', is_expense=False)
        self.txn.transaction_type = 'income'
        self.txn.save()
        self.patch({'description': 'qqq zzz nothing', 'category_id': self.general.id})
        self.assertEqual(self.txn.category.name, 'Other Income')

    def test_an_unchanged_description_still_never_resets(self):
        """Editing only the amount must not wipe a category down to the default."""
        self.txn.category = self.food
        self.txn.description = 'qqq zzz nothing'
        self.txn.save()
        self.patch({'description': 'qqq zzz nothing', 'category_id': self.food.id,
                    'amount': '99.00'})
        self.assertEqual(self.txn.category.name, 'Food & Dining')

    def test_a_deliberate_category_choice_survives_an_unmatched_description(self):
        sports = Category.objects.create(name='Sports', is_expense=True, user=self.user)
        self.patch({'description': 'qqq zzz nothing', 'category_id': sports.id})
        self.assertEqual(self.txn.category.name, 'Sports')
