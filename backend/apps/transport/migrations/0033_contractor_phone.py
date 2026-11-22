from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0032_transportregistration_ended_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="contractor",
            name="phone",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
    ]
