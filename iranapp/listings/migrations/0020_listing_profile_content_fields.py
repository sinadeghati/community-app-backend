from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0019_listing_profile_sync_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="listing",
            name="business_email",
            field=models.EmailField(blank=True, default="", max_length=254),
        ),
        migrations.AddField(
            model_name="listing",
            name="business_offerings",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="listing",
            name="business_updates",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
