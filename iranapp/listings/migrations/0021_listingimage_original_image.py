from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0020_listing_profile_content_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="listingimage",
            name="original_image",
            field=models.ImageField(blank=True, upload_to="listings/originals/"),
        ),
    ]
