"""
Unit tests for EnhancedMerchantCleaner
Tests merchant name cleaning, normalization, and alias functionality
"""
from django.test import TestCase
from sms_parser.merchant_cleaner import get_merchant_cleaner
from transaction.models import Merchant, MerchantAlias


class MerchantCleanerTestCase(TestCase):
    """Test EnhancedMerchantCleaner methods"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.cleaner = get_merchant_cleaner()
    
    def test_clean_merchant_name_removes_suffixes(self):
        """Test that business suffixes are removed"""
        test_cases = [
            ("SWIGGY ONLINE PVT LTD", "Swiggy"),
            ("Amazon India Pvt Ltd", "Amazon India"),
            ("UBER INDIA SYSTEMS PRIVATE LIMITED", "UBER India Systems"),  # UBER is acronym
            ("FLIPKART INTERNET PVT. LTD.", "Flipkart Internet"),
        ]
        
        for raw, expected in test_cases:
            with self.subTest(raw=raw):
                cleaned = self.cleaner.clean_merchant_name(raw)
                self.assertEqual(cleaned, expected)
    
    def test_clean_merchant_name_removes_balance_info(self):
        """Test that balance information is removed"""
        test_cases = [
            ("Zomato Avl Bal Rs.5000", "Zomato"),
            ("AMAZON PAY INDIA PVT LTD Avl Bal 1234.56", "Amazon PAY India"),  # PAY is acronym
        ]
        
        for raw, expected in test_cases:
            with self.subTest(raw=raw):
                cleaned = self.cleaner.clean_merchant_name(raw)
                self.assertEqual(cleaned, expected)
    
    def test_clean_merchant_name_title_case(self):
        """Test that names are converted to title case"""
        test_cases = [
            ("HDFC BANK LTD", "HDFC BANK"),  # HDFC is acronym, BANK is 4 letters all caps
            ("mcdonald's restaurant", "Mcdonald's Restaurant"),
        ]
        
        for raw, expected in test_cases:
            with self.subTest(raw=raw):
                cleaned = self.cleaner.clean_merchant_name(raw)
                self.assertEqual(cleaned, expected)
    
    def test_clean_merchant_name_truncates_long_names(self):
        """Test that names longer than 50 characters are truncated"""
        long_name = "A" * 60 + " PVT LTD"
        cleaned = self.cleaner.clean_merchant_name(long_name)
        self.assertLessEqual(len(cleaned), 50)
    
    def test_find_similar_names(self):
        """Test similarity matching between merchant names"""
        existing_names = ["Swiggy", "Amazon", "Flipkart"]
        
        # Should find Swiggy with lower threshold
        matches = self.cleaner.find_similar_names("SWIGGY ONLINE", existing_names, threshold=0.5)
        self.assertTrue(len(matches) > 0)
        self.assertEqual(matches[0][0], "Swiggy")
        
        # Should find Amazon with lower threshold
        matches = self.cleaner.find_similar_names("Amazon India", existing_names, threshold=0.5)
        self.assertTrue(len(matches) > 0)
        self.assertEqual(matches[0][0], "Amazon")
    
    def test_calculate_similarity(self):
        """Test merchant name similarity calculation"""
        # Test exact match after normalization
        similarity1 = self.cleaner.calculate_similarity("  SWIGGY  ", "swiggy")
        self.assertEqual(similarity1, 1.0)  # Should be exact match after normalization
        
        # Test similar names
        similarity2 = self.cleaner.calculate_similarity("Amazon-India", "amazon india")
        self.assertGreater(similarity2, 0.8)  # Should be very similar
        
        similarity3 = self.cleaner.calculate_similarity("Uber@Bangalore", "uber bangalore")
        self.assertGreater(similarity3, 0.8)  # Should be very similar


class MerchantAliasTestCase(TestCase):
    """Test merchant alias functionality"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.merchant = Merchant.objects.create(
            name='swiggy',
            display_name='Swiggy'
        )
    
    def test_create_alias(self):
        """Test creating a merchant alias"""
        alias = MerchantAlias.objects.create(
            alias='swiggy online',
            canonical_merchant=self.merchant,
            confidence=0.95
        )
        
        self.assertEqual(alias.canonical_merchant, self.merchant)
        self.assertEqual(alias.confidence, 0.95)
    
    def test_find_canonical_merchant(self):
        """Test finding canonical merchant by alias"""
        MerchantAlias.objects.create(
            alias='swiggy online',
            canonical_merchant=self.merchant,
            confidence=0.95
        )
        
        found = MerchantAlias.find_canonical_merchant('swiggy online')
        self.assertEqual(found, self.merchant)
    
    def test_find_canonical_merchant_not_found(self):
        """Test that None is returned when alias not found"""
        found = MerchantAlias.find_canonical_merchant('nonexistent')
        self.assertIsNone(found)
