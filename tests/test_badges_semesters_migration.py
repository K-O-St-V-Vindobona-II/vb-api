"""Alembic revision d5a0da3cf7e9 (semester count of a jubilee band): the
upgrade fills the column from the band names and refuses a band it cannot
read, the constraints hold afterwards, and the downgrade removes the column.

The revision functions run inside the per-test transaction, so the schema
changes are rolled back with it. `downgrade()` first puts the schema into the
state before the revision."""

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

REVISION_FILE = (
    Path(__file__).resolve().parents[1]
    / "alembic/versions/d5a0da3cf7e9_badges_jubilee_semesters.py"
)
CONSTRAINTS = (
    "badges_semesters_check",
    "badges_semesters_group_check",
    "badges_semesters_key",
)


class _Revision:
    def __init__(self, db: Session) -> None:
        self._db = db
        spec = importlib.util.spec_from_file_location(
            "badges_semesters_revision", REVISION_FILE
        )
        assert spec is not None
        assert spec.loader is not None
        self._module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self._module)

    def _run(self, step) -> None:
        self._db.flush()
        connection = self._db.connection()
        with Operations.context(MigrationContext.configure(connection)):
            step()

    def upgrade(self) -> None:
        self._run(self._module.upgrade)

    def downgrade(self) -> None:
        self._run(self._module.downgrade)

    def has_column(self) -> bool:
        return self._db.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'badges' AND column_name = 'semesters')"
            )
        ).scalar_one()

    def constraint_names(self) -> set[str]:
        return set(
            self._db.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid = 'badges'::regclass AND conname LIKE '%semesters%'"
                )
            ).scalars()
        )


@pytest.fixture
def revision(db_session: Session) -> _Revision:
    return _Revision(db_session)


@pytest.fixture
def before(revision: _Revision) -> _Revision:
    """The schema as it was before the revision: no semesters column."""
    revision.downgrade()
    return revision


def _insert(db: Session, name: str, group: str) -> None:
    db.execute(
        text('INSERT INTO badges (name, "group") VALUES (:name, :group)'),
        {"name": name, "group": group},
    )


def _semesters_by_name(db: Session) -> dict[str, int | None]:
    rows = db.execute(text("SELECT name, semesters FROM badges")).tuples().all()
    return dict(rows)


class TestUpgrade:
    def test_the_column_and_constraints_are_absent_before(
        self, before: _Revision
    ) -> None:
        assert not before.has_column()
        assert before.constraint_names() == set()

    def test_the_semesters_are_read_from_the_band_names(
        self, db_session: Session, before: _Revision
    ) -> None:
        _insert(db_session, "50-Semester-Jubelband", "jubelband")
        _insert(db_session, "175-Semester-Jubelband", "jubelband")
        _insert(db_session, "Dankesband", "ehrenzeichen")

        before.upgrade()

        assert _semesters_by_name(db_session) == {
            "50-Semester-Jubelband": 50,
            "175-Semester-Jubelband": 175,
            "Dankesband": None,
        }
        assert before.constraint_names() == set(CONSTRAINTS)

    def test_a_jubilee_band_without_a_readable_number_stops_the_upgrade(
        self, db_session: Session, before: _Revision
    ) -> None:
        _insert(db_session, "Goldenes Jubelband", "jubelband")

        with pytest.raises(IntegrityError, match="badges_semesters_group_check"):
            before.upgrade()

    def test_the_upgrade_waits_at_most_a_few_seconds_for_a_lock(
        self, db_session: Session, before: _Revision
    ) -> None:
        db_session.execute(text("SET LOCAL lock_timeout = 0"))

        before.upgrade()

        assert db_session.execute(text("SHOW lock_timeout")).scalar() == "5s"


class TestDowngrade:
    def test_the_downgrade_removes_column_and_constraints(
        self, db_session: Session, revision: _Revision
    ) -> None:
        _insert_current(db_session, "50-Semester-Jubelband", "jubelband", 50)

        revision.downgrade()

        assert not revision.has_column()
        assert revision.constraint_names() == set()
        assert db_session.execute(text("SELECT name FROM badges")).scalar_one() == (
            "50-Semester-Jubelband"
        )


def _insert_current(db: Session, name: str, group: str, semesters: int | None) -> None:
    db.execute(
        text(
            'INSERT INTO badges (name, "group", semesters) '
            "VALUES (:name, :group, :semesters)"
        ),
        {"name": name, "group": group, "semesters": semesters},
    )


class TestConstraints:
    @pytest.mark.parametrize(
        ("group", "semesters", "constraint"),
        [
            ("jubelband", None, "badges_semesters_group_check"),
            ("ehrenzeichen", 50, "badges_semesters_group_check"),
            ("jubelband", 0, "badges_semesters_check"),
        ],
    )
    def test_a_semester_count_must_match_the_group_and_be_positive(
        self, db_session: Session, group: str, semesters: int | None, constraint: str
    ) -> None:
        with pytest.raises(IntegrityError, match=constraint):
            _insert_current(db_session, "Band", group, semesters)

    def test_two_bands_cannot_share_a_semester_count(self, db_session: Session) -> None:
        _insert_current(db_session, "50-Semester-Jubelband", "jubelband", 50)

        with pytest.raises(IntegrityError, match="badges_semesters_key"):
            _insert_current(db_session, "Noch ein 50er", "jubelband", 50)

    def test_a_badge_without_group_needs_no_semester_count(
        self, db_session: Session
    ) -> None:
        _insert_current(db_session, "Ohne Gruppe", "ehrenzeichen", None)
        db_session.execute(
            text("INSERT INTO badges (name, \"group\") VALUES ('Leer', NULL)")
        )

        assert _semesters_by_name(db_session) == {"Ohne Gruppe": None, "Leer": None}
