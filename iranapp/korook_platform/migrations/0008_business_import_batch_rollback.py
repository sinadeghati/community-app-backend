import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("korook_platform", "0007_business_image_import"),
    ]

    operations = [
        migrations.AddField(
            model_name="businessimportbatch",
            name="last_rollback_deleted_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rollback_deleted_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rollback_deleted_ids",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rollback_skipped",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rollback_skipped_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rolled_back_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="rolled_back_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="business_import_rollbacks",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
