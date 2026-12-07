from django.db import migrations, models
from django.utils import timezone


def seed_slot(apps, schema_editor):
    slot = apps.get_model("geocode", "GeocodeUpstreamSlot")
    slot.objects.get_or_create(pk=1, defaults={"available_at": timezone.now()})


def remove_slot(apps, schema_editor):
    slot = apps.get_model("geocode", "GeocodeUpstreamSlot")
    slot.objects.filter(pk=1).delete()


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="GeocodeUpstreamSlot",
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
                ("available_at", models.DateTimeField()),
            ],
            options={"verbose_name": "Geocoding upstream slot"},
        ),
        migrations.RunPython(seed_slot, remove_slot),
    ]
