from django.contrib import admin
from account.models import Account, AccountType, UserProfile, Bank, UserBank, CheckIn
from account.goal_models import Goal, GoalContribution


class AccountAdmin(admin.ModelAdmin):
    list_display = ['name', 'user', 'type', 'current_balance', 'is_active']
    list_filter = ['type', 'is_active']
    search_fields = ['name', 'user__username']


class AccountTypeAdmin(admin.ModelAdmin):
    list_display = ['name', 'description', 'created_at']


class UserProfileAdmin(admin.ModelAdmin):
    list_display = [
        'user', 'phone_number', 'occupation', 'profile_completed', 
        'streak_count', 'coins', 'diamonds', 'financial_health_score',
        'email_verified', 'phone_verified'
    ]
    list_filter = ['profile_completed', 'email_verified', 'phone_verified', 'occupation']
    search_fields = ['user__username', 'user__email', 'phone_number']
    readonly_fields = ['created_at', 'updated_at', 'last_health_calculation']
    
    fieldsets = (
        ('User Information', {
            'fields': ('user', 'phone_number', 'date_of_birth', 'occupation', 'annual_income')
        }),
        ('Verification Status', {
            'fields': ('email_verified', 'phone_verified', 'phone_verified_at', 'profile_completed')
        }),
        ('Gamification', {
            'fields': ('streak_count', 'longest_streak', 'coins', 'diamonds', 'last_check_in', 'total_check_ins'),
            'classes': ('collapse',)
        }),
        ('Financial Health', {
            'fields': ('financial_health_score', 'last_health_calculation'),
            'classes': ('collapse',)
        }),
        ('SMS Sync', {
            'fields': ('sync_enabled', 'last_synced_at'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


class BankAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'is_active', 'created_at']
    list_filter = ['is_active']
    search_fields = ['name', 'code']


class UserBankAdmin(admin.ModelAdmin):
    list_display = ['user', 'bank', 'added_at']
    list_filter = ['bank']
    search_fields = ['user__username', 'bank__name']


class CheckInAdmin(admin.ModelAdmin):
    list_display = ['user', 'date', 'streak_at_checkin', 'coins_earned', 'created_at']
    list_filter = ['date']
    search_fields = ['user__username']
    readonly_fields = ['created_at']
    date_hierarchy = 'date'


class GoalContributionInline(admin.TabularInline):
    model = GoalContribution
    extra = 0
    fields = ['transaction', 'amount', 'note', 'contribution_date']
    readonly_fields = ['created_at']


class GoalAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'user', 'target_amount', 'current_amount',
        'remaining', 'progress', 'status', 'created_at',
    ]
    list_filter = ['status', 'icon']
    search_fields = ['name', 'user__username']
    readonly_fields = ['created_at', 'updated_at']
    date_hierarchy = 'created_at'
    inlines = [GoalContributionInline]

    @admin.display(description='Remaining')
    def remaining(self, obj):
        return obj.remaining_amount

    @admin.display(description='Progress')
    def progress(self, obj):
        return f"{obj.progress_percentage:.0f}%"


class GoalContributionAdmin(admin.ModelAdmin):
    list_display = ['goal', 'transaction', 'amount', 'contribution_date', 'created_at']
    list_filter = ['contribution_date']
    search_fields = ['goal__name', 'goal__user__username', 'note']
    readonly_fields = ['created_at']
    date_hierarchy = 'contribution_date'


admin.site.register(Account, AccountAdmin)
admin.site.register(AccountType, AccountTypeAdmin)
admin.site.register(UserProfile, UserProfileAdmin)
admin.site.register(Bank, BankAdmin)
admin.site.register(UserBank, UserBankAdmin)
admin.site.register(CheckIn, CheckInAdmin)
admin.site.register(Goal, GoalAdmin)
admin.site.register(GoalContribution, GoalContributionAdmin)
