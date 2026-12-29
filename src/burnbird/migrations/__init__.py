"""The database migrations, run by Alembic (script_location "burnbird:migrations").

Each migration runs in its own transaction and gives up on a lock after ``LOCK_TIMEOUT``: while it
waits for a table, every later query on that table waits behind it. A concurrent index build blocks
nobody but waits for every older transaction on its table, so it gets longer limits.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Final

from alembic import op

LOCK_TIMEOUT: Final = "5s"
CONCURRENT_LOCK_TIMEOUT: Final = "5min"
CONCURRENT_STATEMENT_TIMEOUT: Final = "30min"


@contextmanager
def concurrent_index() -> Generator[None]:
    """Build or drop indexes ``CONCURRENTLY``: outside a transaction, with the longer limits.

    What the migration did before this block is committed first, so keep such a migration to its
    indexes alone.
    """
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{CONCURRENT_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{CONCURRENT_STATEMENT_TIMEOUT}'")
        yield
        # Not reached after an error: the run stops there and its connection is closed.
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        op.execute("RESET statement_timeout")  # back to the limit the connection started with
