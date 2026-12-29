"""A migration that would lock a busy table, rewrite it or break running code fails here.

Every migration after 0010 is rendered to SQL, without a database, and read by Squawk (squawk-cli).
``docs/write-a-migration.md`` shows the safe forms. The last tests run planted migrations through
the real ``env.py`` to prove its time limits.
"""

import inspect
import io
import json
import re
import shutil
import subprocess
import time
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final, override

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from psycopg.errors import LockNotAvailable
from sqlalchemy import Engine, text
from sqlalchemy import inspect as inspect_database
from sqlalchemy.exc import OperationalError

from burnbird import database, migrations
from burnbird.models import Base

PYPROJECT: Final = Path(__file__).resolve().parent.parent / "pyproject.toml"
PAGE: Final = "docs/write-a-migration.md"
# The migrations up to this one are older than the check and are never edited.
LAST_UNCHECKED: Final = "0010"

# Findings of any other rule are ignored, so a new Squawk version brings no rule nobody chose.
RULES: Final = (
    # Holds a lock that blocks reads or writes while Postgres scans the table or builds an index.
    "require-concurrent-index-creation",
    "require-concurrent-index-deletion",
    "require-concurrent-reindex",
    "require-concurrent-partition-detach",
    "ban-concurrent-index-creation-in-transaction",  # Postgres refuses it at deploy
    "adding-foreign-key-constraint",
    "constraint-missing-not-valid",
    "disallowed-unique-constraint",
    "adding-serial-primary-key-field",
    "adding-not-nullable-field",
    # Rewrites or checks again every row, now or at the next change.
    "adding-field-with-default",
    "changing-column-type",
    "ban-create-domain-with-constraint",
    "ban-alter-domain-with-add-constraint",
    # Breaks the code that still runs while the new version is deployed, or loses data.
    "adding-required-field",
    "renaming-column",
    "renaming-table",
    "renaming-object",
    "ban-set-schema",
    "ban-drop-column",
    "ban-drop-table",
    "ban-drop-view",
    "ban-drop-schema",
    "ban-drop-database",
    "ban-drop-type",
    "ban-drop-domain",
    "ban-drop-function",
    "ban-drop-sequence",
    "ban-drop-extension",
    "ban-drop-default",
    "ban-drop-not-null",
    "ban-drop-constraint",
    "ban-drop-generated-expression",
    "ban-alter-identity",
    "ban-truncate-cascade",
)
# SQL that Squawk cannot read was not checked at all.
UNREADABLE: Final = "syntax-error"

# Squawk suggests nothing for what breaks running code, such as a dropped column.
NO_LONGER_USED: Final = "first release code that no longer depends on it, then write an exception"

# Every exception in a migration, as "file: comment"; a new one is a reviewed change here.
EXCEPTIONS: Final[tuple[str, ...]] = ()
_ANY_EXCEPTION: Final = re.compile(r"#\s*squawk\s*:")
_EXCEPTION: Final = re.compile(r"\s*(# squawk: ignore\[([a-z-]+)\]  # \S.{9,})")
# Squawk's own comments would skip the rules above, so SQL may not hold one.
_SQUAWK_COMMENT: Final = re.compile(r"squawk-(?:ignore|disable)")


class _Statements(io.StringIO):
    """The SQL one migration renders, with the migration's own line for each statement."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self._path = path
        self._sql_line = 0
        self._starts: list[int] = []
        self._lines: list[int] = []

    @override
    def write(self, sql: str) -> int:
        frame = inspect.currentframe()
        while frame is not None and frame.f_code.co_filename != self._path:
            frame = frame.f_back
        self._starts.append(self._sql_line)
        self._lines.append(frame.f_lineno if frame is not None else 0)
        self._sql_line += sql.count("\n")
        return super().write(sql)

    def line_of(self, sql_line: int) -> int:
        return self._lines[bisect_right(self._starts, sql_line) - 1]


def _render(script: Script) -> _Statements:
    statements = _Statements(script.path)
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={
            "as_sql": True,
            "literal_binds": True,
            "output_buffer": statements,
            "target_metadata": Base.metadata,
        },
    )
    # One transaction per migration, as env.py runs it.
    statements.write("BEGIN;\n")
    with Operations.context(context):
        try:
            script.module.upgrade()
        except Exception as error:
            raise ValueError(
                f"{Path(script.path).name} cannot be rendered to SQL, so it cannot be checked: a "
                f"migration changes the schema and never reads the database (see {PAGE})"
            ) from error
    statements.write("COMMIT;\n")
    return statements


def _squawk(sql: str) -> list[dict[str, object]]:
    program = shutil.which("squawk")
    assert program is not None, "squawk is not on PATH: run the tests with uv run"
    result = subprocess.run(  # noqa: S603  # path from shutil.which, no shell, fixed arguments
        [program, "--reporter=json", "--pg-version=18.0", f"--include={','.join(RULES)}"],
        input=sql,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    # 0: nothing found, 1: findings; anything else is Squawk's own error, such as an unknown rule.
    assert result.returncode in (0, 1), result.stderr
    findings: list[dict[str, object]] = json.loads(result.stdout)
    return [finding for finding in findings if finding["rule_name"] in (*RULES, UNREADABLE)]


def _check(script: Script) -> tuple[list[str], list[str]]:
    """Return what is wrong with one migration, and the exceptions it holds."""
    path = Path(script.path)
    statements = _render(script)
    sql = statements.getvalue()
    problems: list[str] = []
    exceptions: dict[int, tuple[str, str]] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if match := _EXCEPTION.fullmatch(line):
            exceptions[number] = (match[1], match[2])
        elif _ANY_EXCEPTION.search(line):
            problems.append(
                f"{path.name}:{number}: write an exception alone on the line before the "
                f"statement, as '# squawk: ignore[one-rule]  # reason' (see {PAGE})"
            )
    problems += [
        f"{path.name}:{statements.line_of(number)}: SQL may not hold Squawk's own comments; "
        f"write the exception in Python (see {PAGE})"
        for number, line in enumerate(sql.splitlines())
        if _SQUAWK_COMMENT.search(line)
    ]
    used: set[int] = set()
    for finding in _squawk(sql):
        line_number = statements.line_of(int(str(finding["line"])))
        above = line_number - 1
        while above in exceptions and exceptions[above][1] != finding["rule_name"]:
            above -= 1
        if above in exceptions:
            used.add(above)
        else:
            problems.append(
                f"{path.name}:{line_number}: {finding['rule_name']}: {finding['message']}. "
                f"To fix: {finding['help'] or NO_LONGER_USED} (see {PAGE})"
            )
    problems += [
        f"{path.name}:{number}: remove this exception, nothing is found here: {comment}"
        for number, (comment, _) in exceptions.items()
        if number not in used
    ]
    return problems, [f"{path.name}: {comment}" for comment, _ in exceptions.values()]


def _problems(scripts: ScriptDirectory, listed: Iterable[str]) -> list[str]:
    """Return what is wrong with the migrations after ``LAST_UNCHECKED``, oldest first."""
    problems: list[str] = []
    found: Counter[str] = Counter()
    for script in reversed(list(scripts.walk_revisions(LAST_UNCHECKED, "heads"))):
        if script.revision != LAST_UNCHECKED:
            wrong, exceptions = _check(script)
            problems += wrong
            found.update(exceptions)
    expected = Counter(listed)
    problems += [f"add to EXCEPTIONS: {item}" for item in (found - expected).elements()]
    problems += [f"remove from EXCEPTIONS: {item}" for item in (expected - found).elements()]
    return problems


def test_every_migration_after_0010_is_safe() -> None:
    scripts = ScriptDirectory.from_config(Config(toml_file=str(PYPROJECT)))
    assert _problems(scripts, EXCEPTIONS) == []


# Planted migrations: written to a temporary folder on top of the newest real one, never committed.

PLANTED: Final = '''"""Planted by a test."""

import sqlalchemy as sa
from alembic import op

from burnbird.migrations import concurrent_index

revision = "{revision}"
down_revision = "{down_revision}"


def upgrade() -> None:
{upgrade}


def downgrade() -> None:
{downgrade}
'''

type Plant = Callable[..., Config]


def _indented(body: str) -> str:
    return "\n".join(f"    {line}" for line in body.splitlines())


@pytest.fixture
def plant(tmp_path: Path) -> Plant:
    """Write migrations, each an upgrade or an (upgrade, downgrade) pair; return their config."""

    def write(*bodies: str | tuple[str, str]) -> Config:
        config = Config(toml_file=str(PYPROJECT))
        down_revision = ScriptDirectory.from_config(config).get_current_head()
        for number, body in enumerate(bodies, start=1):
            upgrade, downgrade = body if isinstance(body, tuple) else (body, "pass")
            revision = f"planted_{number}"
            (tmp_path / f"{revision}.py").write_text(
                PLANTED.format(
                    revision=revision,
                    down_revision=down_revision,
                    upgrade=_indented(upgrade),
                    downgrade=_indented(downgrade),
                ),
                encoding="utf-8",
            )
            down_revision = revision
        config.set_main_option("path_separator", "newline")
        config.set_main_option("version_locations", f"burnbird:migrations/versions\n{tmp_path}")
        return config

    return write


def _planted_problems(config: Config, *listed: str) -> list[str]:
    return _problems(ScriptDirectory.from_config(config), (*EXCEPTIONS, *listed))


UNSAFE_INDEX: Final = 'op.create_index("ix_planted", "job", ["run_id"])'
UNSAFE_COLUMN: Final = 'op.add_column("job", sa.Column("planted", sa.Text(), nullable=False))'
UNSAFE_KEY: Final = 'op.create_foreign_key("fk_planted", "job", "account", ["run_id"], ["id"])'


@pytest.mark.parametrize(
    ("upgrade", "rule", "fix"),
    [
        (UNSAFE_INDEX, "require-concurrent-index-creation", "`concurrently`"),
        (UNSAFE_COLUMN, "adding-required-field", "non-volatile default"),
        (UNSAFE_KEY, "adding-foreign-key-constraint", "`not valid`"),
        ('op.drop_column("job", "run_id")', "ban-drop-column", "first release code"),
    ],
)
def test_an_unsafe_migration_is_stopped_with_what_to_do(
    plant: Plant, upgrade: str, rule: str, fix: str
) -> None:
    # A foreign key checked at once breaks two rules, each reported with its own fix.
    problems = _planted_problems(plant(upgrade))
    [problem] = [item for item in problems if item.startswith(f"planted_1.py:13: {rule}: ")]
    assert fix in problem.partition("To fix: ")[2]
    assert PAGE in problem


SAFE_INDEX: Final = """\
with concurrent_index():
    op.drop_index("ix_planted", "job", if_exists=True, postgresql_concurrently=True)
    op.create_index("ix_planted", "job", ["run_id"], postgresql_concurrently=True)"""
SAFE_COLUMN: Final = """\
op.add_column("job", sa.Column("planted", sa.Text(), server_default="", nullable=False))"""
SAFE_KEY: Final = """\
op.create_foreign_key(
    "fk_planted", "job", "account", ["run_id"], ["id"], postgresql_not_valid=True
)"""
VALIDATE_KEY: Final = 'op.execute("ALTER TABLE job VALIDATE CONSTRAINT fk_planted")'


@pytest.mark.parametrize("upgrades", [(SAFE_INDEX,), (SAFE_COLUMN,), (SAFE_KEY, VALIDATE_KEY)])
def test_the_safe_version_passes(plant: Plant, upgrades: tuple[str, ...]) -> None:
    assert _planted_problems(plant(*upgrades)) == []


NEW_TABLE: Final = """\
op.create_table(
    "planted",
    sa.Column("id", sa.BigInteger(), nullable=False),
    sa.Column("account_id", sa.BigInteger(), nullable=False),
    sa.Column("name", sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(["account_id"], ["account.id"], name="fk_planted", ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id", name="pk_planted"),
    sa.UniqueConstraint("name", name="uq_planted"),
)
op.create_index("ix_planted", "planted", ["account_id"])"""


def test_a_new_table_with_its_key_and_index_passes(plant: Plant) -> None:
    # The most common migration: nobody uses the table yet, so a false alarm here would only teach
    # people to write exceptions.
    assert _planted_problems(plant(NEW_TABLE)) == []


def test_a_migration_that_uses_what_it_reads_is_stopped(plant: Plant) -> None:
    config = plant('op.get_bind().execute(sa.text("SELECT 1")).scalar_one()')
    with pytest.raises(ValueError, match="cannot be rendered to SQL"):
        _planted_problems(config)


EXCEPTION: Final = "# squawk: ignore[adding-required-field]  # the table is still empty"
LISTED: Final = f"planted_1.py: {EXCEPTION}"


def test_a_listed_exception_with_its_reason_passes(plant: Plant) -> None:
    assert _planted_problems(plant(f"{EXCEPTION}\n{UNSAFE_COLUMN}"), LISTED) == []


def test_an_unlisted_exception_is_stopped(plant: Plant) -> None:
    assert _planted_problems(plant(f"{EXCEPTION}\n{UNSAFE_COLUMN}")) == [
        f"add to EXCEPTIONS: {LISTED}"
    ]


def test_a_listed_exception_that_is_gone_is_stopped(plant: Plant) -> None:
    assert _planted_problems(plant(SAFE_COLUMN), LISTED) == [f"remove from EXCEPTIONS: {LISTED}"]


@pytest.mark.parametrize("statement", [SAFE_COLUMN, UNSAFE_INDEX])
def test_an_exception_that_excuses_nothing_is_stopped(plant: Plant, statement: str) -> None:
    problems = _planted_problems(plant(f"{EXCEPTION}\n{statement}"), LISTED)
    assert (
        f"planted_1.py:13: remove this exception, nothing is found here: {EXCEPTION}" in problems
    )


@pytest.mark.parametrize(
    "upgrade",
    [
        f"# squawk: ignore[adding-required-field]\n{UNSAFE_COLUMN}",
        f"# squawk: ignore[adding-required-field]  # empty\n{UNSAFE_COLUMN}",
        f"# squawk: ignore  # the table is still empty\n{UNSAFE_COLUMN}",
        f"{UNSAFE_COLUMN}  {EXCEPTION}",
    ],
)
def test_an_exception_in_another_form_is_stopped(plant: Plant, upgrade: str) -> None:
    problems = _planted_problems(plant(upgrade))
    assert any("write an exception alone on the line" in problem for problem in problems)
    assert any("adding-required-field: " in problem for problem in problems)


def test_squawk_s_own_comment_in_sql_is_stopped(plant: Plant) -> None:
    sql = "-- squawk-ignore ban-drop-table\\nDROP TABLE job"
    [problem] = _planted_problems(plant(f'op.execute("{sql}")'))
    assert problem.startswith("planted_1.py:13: SQL may not hold Squawk's own comments")


# The limits, shortened so the tests are quick: the statement limit is the later one, as it really
# is, so an error says which of the two stopped the migration.
SHORT_LOCK: Final = "300ms"
SHORT_STATEMENT_MILLISECONDS: Final = 2_000


@pytest.fixture
def run_planted(
    plant: Plant, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., None]]:
    """Run planted migrations through the real env.py, and take them back after the test."""
    monkeypatch.setenv(database.DATABASE_URL_VARIABLE, database_url)
    monkeypatch.setattr(migrations, "LOCK_TIMEOUT", SHORT_LOCK)
    monkeypatch.setattr(database, "STATEMENT_TIMEOUT_MILLISECONDS", SHORT_STATEMENT_MILLISECONDS)
    head = ScriptDirectory.from_config(Config(toml_file=str(PYPROJECT))).get_current_head()
    assert head is not None
    planted: list[Config] = []

    def run(*bodies: tuple[str, str]) -> None:
        planted.append(plant(*bodies))
        command.upgrade(planted[-1], "heads")

    yield run
    for config in planted:
        command.downgrade(config, head)


CREATE_TABLE: Final = 'op.create_table("planted", sa.Column("id", sa.BigInteger()))'
CREATE_TABLE_AND_INDEX: Final = f"""\
{CREATE_TABLE}
with concurrent_index():
    op.create_index("ix_planted", "planted", ["id"], postgresql_concurrently=True)"""


# The second case proves that the normal limits are back after a concurrent build.
@pytest.mark.parametrize("before", [CREATE_TABLE, CREATE_TABLE_AND_INDEX])
def test_a_locked_table_stops_only_its_own_migration(
    run_planted: Callable[..., None], engine: Engine, before: str
) -> None:
    with engine.connect() as reader:
        reader.execute(text("LOCK TABLE job IN ACCESS SHARE MODE"))
        with pytest.raises(OperationalError, match="due to lock timeout") as raised:
            run_planted(
                (before, 'op.drop_table("planted")'),
                (SAFE_COLUMN, 'op.drop_column("job", "planted")'),
            )
    assert isinstance(raised.value.orig, LockNotAvailable)
    assert inspect_database(engine).has_table("planted")
    with engine.connect() as connection:
        revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert revision == "planted_1"


BUILD_AGE: Final = text(
    "SELECT extract(epoch FROM clock_timestamp() - query_start) * 1000 FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock' "
    "AND query LIKE 'CREATE INDEX CONCURRENTLY ix_planted%'"
)


def test_a_concurrent_index_outwaits_the_normal_limits(
    run_planted: Callable[..., None], engine: Engine
) -> None:
    drop = """\
with concurrent_index():
    op.drop_index("ix_planted", "job", postgresql_concurrently=True)"""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.connect() as writer, engine.connect() as watcher:
            # What an open transaction that wrote to the table holds: the build waits for its end.
            writer.execute(text("LOCK TABLE job IN ROW EXCLUSIVE MODE"))
            build = pool.submit(run_planted, (SAFE_INDEX, drop))
            deadline = time.monotonic() + 20
            waited = 0.0
            while waited <= SHORT_STATEMENT_MILLISECONDS + 200 and not build.done():
                assert time.monotonic() < deadline, "the build never waited for the writer"
                time.sleep(0.05)
                waited = float(watcher.scalar(BUILD_AGE) or 0)
                watcher.rollback()
        build.result(timeout=20)
    assert waited > SHORT_STATEMENT_MILLISECONDS
    with engine.connect() as connection:
        valid = connection.scalar(
            text("SELECT indisvalid FROM pg_index WHERE indexrelid = 'ix_planted'::regclass")
        )
    assert valid is True
