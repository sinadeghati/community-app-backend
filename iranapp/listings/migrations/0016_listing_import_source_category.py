from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0015_listing_import_source_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="listing",
            name="import_source_category",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
