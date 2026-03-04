from django.db import migrations, models
import django.db.models.deletion
from django.conf import settings


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('transaction', '0010_merchantcategorymap'),
    ]

    operations = [
        # Step 1: Create Merchant model
        migrations.CreateModel(
            name='Merchant',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(db_index=True, help_text='Normalized merchant name (lowercase, trimmed)', max_length=200, unique=True)),
                ('display_name', models.CharField(blank=True, help_text='User-friendly display name', max_length=200)),
                ('icon', models.CharField(blank=True, help_text='Emoji or icon identifier', max_length=100)),
                ('logo_url', models.URLField(blank=True, help_text='URL to merchant logo')),
                ('website', models.URLField(blank=True, help_text='Merchant website')),
                ('is_verified', models.BooleanField(default=False, help_text='Whether this merchant is verified/curated')),
                ('transaction_count', models.PositiveIntegerField(default=0, help_text='Number of transactions with this merchant')),
                ('aliases', models.JSONField(blank=True, default=list, help_text='Alternative names/spellings for this merchant')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('category', models.ForeignKey(blank=True, help_text='Default category for this merchant', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='merchants', to='transaction.category')),
            ],
            options={
                'verbose_name': 'Merchant',
                'verbose_name_plural': 'Merchants',
                'ordering': ['name'],
            },
        ),
        
        # Step 2: Add indexes to Merchant
        migrations.AddIndex(
            model_name='merchant',
            index=models.Index(fields=['name'], name='transaction_name_9b1e25_idx'),
        ),
        migrations.AddIndex(
            model_name='merchant',
            index=models.Index(fields=['category'], name='transaction_categor_2d4cbf_idx'),
        ),
        
        # Step 3: Rename merchant to merchant_raw in Transaction
        migrations.RenameField(
            model_name='transaction',
            old_name='merchant',
            new_name='merchant_raw',
        ),
        
        # Step 4: Add new merchant FK to Transaction
        migrations.AddField(
            model_name='transaction',
            name='merchant',
            field=models.ForeignKey(blank=True, help_text='Merchant/vendor for this transaction', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='transactions', to='transaction.merchant'),
        ),
        
        # Step 5: Add index for merchant FK in Transaction
        migrations.AddIndex(
            model_name='transaction',
            index=models.Index(fields=['merchant'], name='transaction_merchan_e9e3a9_idx'),
        ),
        
        # Step 6: Remove old indexes from MerchantCategoryMap
        migrations.RemoveIndex(
            model_name='merchantcategorymap',
            name='transaction_merchan_c6a57e_idx',
        ),
        migrations.RemoveIndex(
            model_name='merchantcategorymap',
            name='transaction_user_id_fa5168_idx',
        ),
        
        # Step 7: Remove unique_together from MerchantCategoryMap
        migrations.AlterUniqueTogether(
            name='merchantcategorymap',
            unique_together=set(),
        ),
        
        # Step 8: Remove merchant_name field from MerchantCategoryMap
        migrations.RemoveField(
            model_name='merchantcategorymap',
            name='merchant_name',
        ),
        
        # Step 9: Add merchant FK to MerchantCategoryMap
        migrations.AddField(
            model_name='merchantcategorymap',
            name='merchant',
            field=models.ForeignKey(blank=True, help_text='The merchant being mapped', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='category_mappings', to='transaction.merchant'),
        ),
        
        # Step 10: Add new unique_together for MerchantCategoryMap
        migrations.AlterUniqueTogether(
            name='merchantcategorymap',
            unique_together={('user', 'merchant')},
        ),
        
        # Step 11: Add new indexes to MerchantCategoryMap
        migrations.AddIndex(
            model_name='merchantcategorymap',
            index=models.Index(fields=['merchant'], name='transaction_merchan_d5bf81_idx'),
        ),
        migrations.AddIndex(
            model_name='merchantcategorymap',
            index=models.Index(fields=['user', 'merchant'], name='transaction_user_id_a50c07_idx'),
        ),
    ]
