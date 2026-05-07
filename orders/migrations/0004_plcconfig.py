from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0003_planbatch'),
    ]

    operations = [
        migrations.CreateModel(
            name='PLCConfig',
            fields=[
                ('id', models.PositiveIntegerField(default=1, primary_key=True, serialize=False)),
                ('ip', models.CharField(default='192.168.0.1', max_length=64, verbose_name='PLC IP')),
                ('rack', models.IntegerField(default=0, verbose_name='机架')),
                ('slot', models.IntegerField(default=1, verbose_name='插槽')),
                ('port', models.IntegerField(default=102, verbose_name='端口')),
                ('address_config', models.JSONField(blank=True, default=dict, verbose_name='点位地址表')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
            ],
            options={
                'verbose_name': 'PLC配置',
                'verbose_name_plural': 'PLC配置',
                'db_table': 'plc_config',
            },
        ),
    ]
