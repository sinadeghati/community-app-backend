from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("geocode", "0001_geocodeupstreamslot"),
    ]

    operations = [
        migrations.CreateModel(
            name="GeocodeResultCache",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("cache_key", models.CharField(max_length=128, unique=True)),
                ("payload", models.JSONField()),
                ("expires_at", models.DateTimeField(db_index=True)),
            ],
            options={"verbose_name": "Geocoding result cache"},
        ),
    ]
