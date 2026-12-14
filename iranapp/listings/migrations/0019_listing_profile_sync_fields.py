from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0018_listing_import_source_category"),
    ]

    operations = [
        migrations.AddField(
            model_name="listing",
            name="street_address",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="listing",
            name="postal_code",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="listing",
            name="business_hours",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="listing",
            name="hours_configured",
            field=models.BooleanField(default=False),
        ),
    ]
