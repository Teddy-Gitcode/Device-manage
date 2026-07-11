from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('devices', '0017_print_job'),
    ]

    operations = [
        migrations.CreateModel(
            name='AlertConfig',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('recipients', models.TextField(blank=True, default='')),
                ('low_toner_threshold', models.PositiveIntegerField(default=10)),
            ],
            options={
                'verbose_name': 'Alert configuration',
            },
        ),
    ]
