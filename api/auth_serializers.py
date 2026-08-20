from rest_framework import serializers
from django.contrib.auth.models import User
from account.models import UserProfile, Bank, UserBank
from django.core.cache import cache
import re
import secrets


class SignupSerializer(serializers.Serializer):
    """Phone-only signup. (Email auth was removed; Google sign-up has its own path.)"""
    phone = serializers.CharField()
    method = serializers.ChoiceField(choices=['phone'], default='phone', required=False)

    def validate(self, data):
        phone = (data.get('phone') or '').strip()

        if not phone:
            raise serializers.ValidationError({"phone": "Phone number is required"})
        # Basic E.164-ish validation
        if not re.match(r'^\+?[1-9]\d{1,14}$', phone):
            raise serializers.ValidationError({"phone": "Invalid phone number format"})
        # Check if phone already exists
        if UserProfile.objects.filter(phone_number=phone).exists():
            raise serializers.ValidationError({"phone": "User with this phone number already exists"})

        data['phone'] = phone
        data['method'] = 'phone'
        return data

    def store_signup_data(self, validated_data):
        """
        Store signup data in cache temporarily until OTP is verified.
        Returns a unique signup token.
        """
        identifier = validated_data.get('phone')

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
        return create_user_from_signup_data(validated_data)


class CompleteProfileSerializer(serializers.Serializer):
    # Onboarding is name-only now; the rest are optional (kept for back-compat).
    user_id = serializers.IntegerField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    occupation = serializers.ChoiceField(choices=UserProfile.OCCUPATION_CHOICES, required=False)
    annual_income = serializers.ChoiceField(choices=UserProfile.INCOME_CHOICES, required=False)
    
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
        user.last_name = validated_data.get('last_name', '') or ''
        user.save()

        # Update profile — only set optional detail fields when provided.
        profile = user.profile
        if validated_data.get('date_of_birth'):
            profile.date_of_birth = validated_data['date_of_birth']
        if validated_data.get('occupation'):
            profile.occupation = validated_data['occupation']
        if validated_data.get('annual_income'):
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
            'auth_provider', 'profile_picture',
            'date_of_birth', 'occupation', 'annual_income',
            'profile_completed', 'email_verified', 'phone_verified',
            'phone_verified_at', 'created_at',
            # Gamification fields
            'streak_count', 'longest_streak', 'coins', 'diamonds',
            'last_check_in', 'total_check_ins',
            # Financial health
            'financial_health_score', 'last_health_calculation',
            'emergency_fund_target', 'emergency_fund_current',
        ]


def create_user_from_signup_data(signup_data):
    """
    Create a phone user account from cached signup data after OTP verification.
    Returns the created user.
    """
    from django.utils import timezone

    phone = signup_data.get('phone', '')
    username = phone.replace('+', '').replace('-', '')

    # Ensure username is unique
    base_username = username
    counter = 1
    while User.objects.filter(username=username).exists():
        username = f"{base_username}{counter}"
        counter += 1

    user = User.objects.create_user(username=username, email='')

    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.phone_number = phone
    profile.phone_verified = True
    profile.phone_verified_at = timezone.now()
    profile.auth_provider = 'phone'
    profile.save()

    return user


def find_user_by_google_sub(sub):
    """Returning Google user — match by the stable Google subject id. None if new."""
    profile = UserProfile.objects.filter(google_sub=sub).first()
    return profile.user if profile else None


def link_google_to_phone(claims, phone):
    """
    Link a verified Google identity to a (verified) phone number, making phone
    the universal key so a person never ends up with two accounts.

    - If an account already exists for `phone` -> attach Google to it (log in).
    - Otherwise -> create a new account carrying BOTH phone + email + google.

    `claims` is from verify_google_id_token; `phone` is OTP-verified by the caller.
    Returns (user, is_new_user).
    """
    from django.utils import timezone

    sub = claims['sub']
    email = claims.get('email', '')
    name = claims.get('name', '')
    given = claims.get('given_name', '')
    family = claims.get('family_name', '')
    picture = claims.get('picture', '')
    first_name = given or (name.split(' ')[0] if name else '')
    last_name = family or (' '.join(name.split(' ')[1:]) if name and ' ' in name else '')

    profile = UserProfile.objects.filter(phone_number=phone).first()
    if profile:
        # Existing phone account -> attach the Google identity to it.
        user = profile.user
        profile.google_sub = sub
        profile.phone_verified = True
        profile.phone_verified_at = timezone.now()
        profile.email_verified = True
        if picture and not profile.profile_picture:
            profile.profile_picture = picture
        profile.save()
        if not user.email and email:
            user.email = email
        if not user.first_name and first_name:
            user.first_name = first_name[:150]
            user.last_name = last_name[:150]
        user.save()
        return user, False

    # No account for this phone -> create one with phone + email + google linked.
    base_username = email.split('@')[0] if email else f'g_{sub[:12]}'
    base_username = re.sub(r'[^a-zA-Z0-9_.-]', '', base_username) or f'g_{sub[:12]}'
    username = base_username
    counter = 1
    while User.objects.filter(username=username).exists():
        username = f"{base_username}{counter}"
        counter += 1

    user = User.objects.create_user(username=username, email=email)
    user.first_name = first_name[:150]
    user.last_name = last_name[:150]
    user.save()

    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.google_sub = sub
    profile.phone_number = phone
    profile.phone_verified = True
    profile.phone_verified_at = timezone.now()
    profile.auth_provider = 'google'
    profile.email_verified = bool(claims.get('email_verified'))
    profile.profile_picture = picture or ''
    profile.profile_completed = bool(first_name)
    profile.save()
    return user, True

    return user, True
