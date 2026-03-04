from django.contrib import admin
from transaction.models import Transaction, Category, Merchant, MerchantCategoryMap


class TransactionAdmin(admin.ModelAdmin):
    list_display = ['id', 'date', 'account_name', 'merchant_name', 'category', 'amount', 'transaction_type']
    list_filter = ['transaction_type', 'category', 'is_auto']
    search_fields = ['account__name', 'description', 'merchant__name', 'merchant_raw']
    raw_id_fields = ['merchant']

    def account_name(self, obj):
        return obj.account.name if obj.account else None

    def merchant_name(self, obj):
        if obj.merchant:
            return obj.merchant.display_name
        return obj.merchant_raw or None

    account_name.short_description = 'Account'
    merchant_name.short_description = 'Merchant'

    def save_model(self, request, obj, form, change):
        from account.models import Account
        transaction = Transaction.objects.filter(id=obj.id).first()
        if not transaction:
            prev_account_id = None
            prev_amount = 0
            prev_category = None
        else:
            prev_account_id = transaction.account_id
            prev_amount = transaction.amount
            prev_category = transaction.category

        super().save_model(request, obj, form, change)
        new_account_id = obj.account_id
        new_amount = obj.amount

        # Update MerchantCategoryMap if category changed
        if obj.merchant and obj.category:
            if prev_category is None or (prev_category and prev_category.id != obj.category.id):
                MerchantCategoryMap.update_or_create_mapping(
                    merchant=obj.merchant,
                    category=obj.category,
                    user=obj.user,
                    is_user_defined=True
                )

        if prev_account_id != new_account_id:
            new_account = Account.objects.filter(id=new_account_id).first()
            if new_account:
                new_account.current_balance += new_amount
                new_account.save()

            prev_account = Account.objects.filter(id=prev_account_id).first()
            if prev_account:
                prev_account.current_balance -= prev_amount
                prev_account.save()

        else:
            amount_diff = new_amount - prev_amount
            account = Account.objects.filter(id=obj.account_id).first()
            if account:
                account.current_balance += amount_diff
                account.save()

    def delete_model(self, request, obj):
        from account.models import Account
        account = Account.objects.filter(id=obj.account_id).first()
        if account:
            account.current_balance -= obj.amount
            account.save()
        super().delete_model(request, obj)


class CategoryAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'icon', 'is_expense', 'created_at']
    list_filter = ['is_expense']
    search_fields = ['name']


class MerchantAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'display_name', 'category', 'icon', 'is_verified', 'transaction_count', 'updated_at']
    list_filter = ['is_verified', 'category']
    search_fields = ['name', 'display_name']
    readonly_fields = ['transaction_count', 'created_at', 'updated_at']
    raw_id_fields = ['category']


class MerchantCategoryMapAdmin(admin.ModelAdmin):
    list_display = ['id', 'merchant', 'category', 'user', 'is_user_defined', 'usage_count', 'confidence_score', 'updated_at']
    list_filter = ['is_user_defined', 'category']
    search_fields = ['merchant__name', 'merchant__display_name', 'category__name']
    readonly_fields = ['usage_count', 'created_at', 'updated_at']
    raw_id_fields = ['merchant', 'category']


admin.site.register(Transaction, TransactionAdmin)
admin.site.register(Category, CategoryAdmin)
admin.site.register(Merchant, MerchantAdmin)
admin.site.register(MerchantCategoryMap, MerchantCategoryMapAdmin)
