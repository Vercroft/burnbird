# Write a safe migration

`tests/test_migration_safety.py` refuses a migration that would lock a busy table, rewrite it or break the code still
running during a deploy. A migration changes the schema only, runs in its own transaction, and gives up after 5 seconds
on a lock or 30 seconds on a statement.

**An index**, in a migration of its own. The drop clears what a failed build leaves behind.

```python
from burnbird.migrations import concurrent_index

with concurrent_index():
    op.drop_index("ix_job_run_id", "job", if_exists=True, postgresql_concurrently=True)
    op.create_index("ix_job_run_id", "job", ["run_id"], postgresql_concurrently=True)
```

**A required column**: give it a constant default.

```python
op.add_column("job", sa.Column("source", sa.Text(), server_default="", nullable=False))
```

**A foreign key or a check**: add it unchecked, then check the stored rows in the next migration.

```python
op.create_foreign_key("fk_job_x", "job", "account", ["x"], ["id"], postgresql_not_valid=True)
```

```python
op.execute("ALTER TABLE job VALIDATE CONSTRAINT fk_job_x")
```

**When a migration gives up** ("canceling statement due to lock timeout"), the ones before it stay applied. Run
`alembic upgrade head` again once the long transaction has ended.

**A drop or a rename** needs an exception: first release code that no longer uses the old name, then drop it. An
exception stands alone on the line before the statement, names one rule and says why it is safe here. Add it to
`EXCEPTIONS` in the test too.

```python
# squawk: ignore[ban-drop-column]  # no released code has read this column since 0012
op.drop_column("job", "old_name")
```
