from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("korook_platform", "0006_business_import_batch"),
    ]

    operations = [
        migrations.AddField(
            model_name="businessimportbatch",
            name="applied_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="created_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="created_rows",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="failed_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="failed_rows",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="last_created_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="businessimportbatch",
            name="source_csv",
            field=models.TextField(blank=True, default=""),
        ),
    ]
