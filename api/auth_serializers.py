from rest_framework import serializers
from django.contrib.auth.models import User
from account.models import UserProfile, Bank, UserBank
from django.core.cache import cache
import re
import secrets


class SignupSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(required=False, allow_blank=True)
    method = serializers.ChoiceField(choices=['email', 'phone'])
    
    def validate(self, data):
        method = data.get('method')
        email = data.get('email')
        phone = data.get('phone')
        
        # Validate based on method
        if method == 'email':
            if not email:
                raise serializers.ValidationError({"email": "Email is required when method is 'email'"})
            # Check if email already exists
            if User.objects.filter(email=email).exists():
                raise serializers.ValidationError({"email": "User with this email already exists"})
        
        elif method == 'phone':
            if not phone:
                raise serializers.ValidationError({"phone": "Phone is required when method is 'phone'"})
            # Validate phone format (basic validation)
            if not re.match(r'^\+?[1-9]\d{1,14}$', phone):
                raise serializers.ValidationError({"phone": "Invalid phone number format"})
            # Check if phone already exists
            if UserProfile.objects.filter(phone_number=phone).exists():
                raise serializers.ValidationError({"phone": "User with this phone number already exists"})
        
        return data
    
    def store_signup_data(self, validated_data):
        """
        Store signup data in cache temporarily until OTP is verified.
        Returns a unique signup token.
        """
        method = validated_data['method']
        identifier = validated_data.get('phone') if method == 'phone' else validated_data.get('email')
        
        # Generate a unique signup token
        signup_token = secrets.token_urlsafe(32)
        
        # Store signup data in cache for 15 minutes
        cache_key = f"signup_data:{signup_token}"
        cache.set(cache_key, validated_data, 900)  # 15 minutes
        
        # Also store by identifier for easy lookup during verification
        identifier_key = f"signup_token:{identifier}"
        cache.set(identifier_key, signup_token, 900)
        
        return signup_token
    
    def create(self, validated_data):
        method = validated_data['method']
        email = validated_data.get('email', '')
        phone = validated_data.get('phone', '')
        
        # Create username from email or phone
        if method == 'email':
            username = email.split('@')[0]
        else:
            username = phone.replace('+', '').replace('-', '')
        
        # Ensure username is unique
        base_username = username
        counter = 1
        while User.objects.filter(username=username).exists():
            username = f"{base_username}{counter}"
            counter += 1
        
        # Create user
        user = User.objects.create_user(
            username=username,
            email=email if method == 'email' else '',
        )
        
        # Create or update profile
        profile, created = UserProfile.objects.get_or_create(user=user)
        if method == 'phone':
            profile.phone_number = phone
            profile.phone_verified = False
        elif method == 'email':
            profile.email_verified = False
        profile.save()
        
        return user


class CompleteProfileSerializer(serializers.Serializer):
    user_id = serializers.IntegerField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    date_of_birth = serializers.DateField()
    occupation = serializers.ChoiceField(choices=UserProfile.OCCUPATION_CHOICES)
    annual_income = serializers.ChoiceField(choices=UserProfile.INCOME_CHOICES)
    
    def validate_user_id(self, value):
        try:
            User.objects.get(id=value)
        except User.DoesNotExist:
            raise serializers.ValidationError("User not found")
        return value
    
    def update(self, instance, validated_data):
        user_id = validated_data['user_id']
        user = User.objects.get(id=user_id)
        
        # Update user fields
        user.first_name = validated_data['first_name']
        user.last_name = validated_data['last_name']
        user.save()
        
        # Update profile
        profile = user.profile
        profile.date_of_birth = validated_data['date_of_birth']
        profile.occupation = validated_data['occupation']
        profile.annual_income = validated_data['annual_income']
        profile.profile_completed = True
        profile.save()
        
        return user


class UserProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source='user.email', read_only=True)
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    
    class Meta:
        model = UserProfile
        fields = [
            'email', 'phone_number', 'first_name', 'last_name',
            'date_of_birth', 'occupation', 'annual_income',
            'profile_completed', 'email_verified', 'phone_verified',
            'phone_verified_at', 'created_at',
            # Gamification fields
            'streak_count', 'longest_streak', 'coins', 'diamonds',
            'last_check_in', 'total_check_ins',
            # Financial health
            'financial_health_score', 'last_health_calculation'
        ]


def create_user_from_signup_data(signup_data):
    """
    Create a user account from cached signup data after OTP verification.
    Returns the created user.
    """
    method = signup_data['method']
    email = signup_data.get('email', '')
    phone = signup_data.get('phone', '')
    
    # Create username from email or phone
    if method == 'email':
        username = email.split('@')[0]
    else:
        username = phone.replace('+', '').replace('-', '')
    
    # Ensure username is unique
    base_username = username
    counter = 1
    while User.objects.filter(username=username).exists():
        username = f"{base_username}{counter}"
        counter += 1
    
    # Create user
    user = User.objects.create_user(
        username=username,
        email=email if method == 'email' else '',
    )
    
    # Create or update profile
    profile, created = UserProfile.objects.get_or_create(user=user)
    if method == 'phone':
        profile.phone_number = phone
        profile.phone_verified = True
        # Set phone_verified_at timestamp
        from django.utils import timezone
        profile.phone_verified_at = timezone.now()
    elif method == 'email':
        profile.email_verified = True
    profile.save()
    
    return user
