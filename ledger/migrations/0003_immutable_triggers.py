"""On PostgreSQL, make the database itself refuse UPDATE and DELETE on ledger and audit rows.
Other databases (SQLite in local dev) rely on the model-level guard in common.models.ImmutableModel."""
from django.db import migrations

TABLES = ["ledger_movement", "ledger_line", "common_auditlog"]

CREATE_FUNCTION = """
CREATE OR REPLACE FUNCTION paysplit_block_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Ledger and audit rows are immutable (% on %)', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""


def add_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(CREATE_FUNCTION, params=None)  # params=None: the % signs are for plpgsql, not Django
    for table in TABLES:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table};")
        schema_editor.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION paysplit_block_change();"
        )


def remove_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in TABLES:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table};")
    schema_editor.execute("DROP FUNCTION IF EXISTS paysplit_block_change();")


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0002_initial"),
        ("common", "0002_initial"),
    ]
    operations = [migrations.RunPython(add_triggers, remove_triggers)]
