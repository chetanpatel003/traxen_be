from django.contrib import admin
from .models import SMSMessage


@admin.register(SMSMessage)
class SMSMessageAdmin(admin.ModelAdmin):
    list_display = ['sender', 'received_at', 'processed', 'transaction_created', 'created_at']
    list_filter = ['processed', 'transaction_created', 'sender']
    search_fields = ['sender', 'message_body']
    readonly_fields = ['created_at']
