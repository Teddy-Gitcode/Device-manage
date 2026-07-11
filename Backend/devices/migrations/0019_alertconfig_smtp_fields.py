from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('devices', '0018_alert_config'),
    ]

    operations = [
        migrations.AddField(
            model_name='alertconfig',
            name='from_email',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='alertconfig',
            name='smtp_user',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='alertconfig',
            name='smtp_password',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
    ]
