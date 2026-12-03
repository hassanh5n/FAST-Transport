from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("transport", "0034_routeplan_contractor_ids")]

    operations = [
        migrations.AddField(
            model_name="semester",
            name="bus_setup_status",
            field=models.CharField(
                choices=[("new", "New"), ("deferred", "Deferred"), ("complete", "Complete")],
                default="new",
                max_length=8,
            ),
        ),
    ]
