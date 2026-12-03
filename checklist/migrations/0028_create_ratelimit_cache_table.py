from django.core.management import call_command
from django.db import migrations


def create_cache_tables(apps, schema_editor):
    """Create DatabaseCache tables (e.g. `ratelimit_cache`) if any are configured.

    No-op when every cache uses another backend (e.g. Redis). Idempotent.
    """
    call_command('createcachetable', database=schema_editor.connection.alias, verbosity=0)


class Migration(migrations.Migration):

    dependencies = [
        ('checklist', '0027_pass_fail_choices_and_upload_validators'),
    ]

    operations = [
        migrations.RunPython(create_cache_tables, migrations.RunPython.noop),
    ]
