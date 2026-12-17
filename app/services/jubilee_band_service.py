"""Planning list of jubilee bands for the member database.

A member reaches the N-semester jubilee band in the N-th semester of
membership. The semester of the reception date (aufnahmedatum) counts as the
first one; without a usable reception date, the burschung date stands in.
Semesters follow the convention of the roles list: summer from 1 February to
31 July, winter from 1 August to 31 January, so January belongs to the winter
semester of the previous year.

Semesters are numbered consecutively (year * 2, plus 1 for the winter
semester), which turns "N semesters later" into plain addition.
"""

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import format_fuzzy_date
from app.models.badge import Badge
from app.models.enums import BadgeGroup
from app.models.member import Member

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

    from sqlalchemy.orm import Session

BasisKind = Literal["aufnahme", "burschung"]

# Accuracy scale of the member's fuzzy dates: 0 unknown, 1 year, 2 month, 3 day.
_YEAR_ONLY = 1


def semester_of(day: date) -> int:
    """Consecutive number of the semester that contains `day`."""
    if day.month == 1:
        return (day.year - 1) * 2 + 1
    if day.month <= 7:
        return day.year * 2
    return day.year * 2 + 1


def semester_label(semester: int) -> str:
    """The semester as written in the association, e.g. "SS 2027" or
    "WS 2026/27"."""
    year, is_winter = divmod(semester, 2)
    if is_winter:
        return f"WS {year}/{(year + 1) % 100:02d}"
    return f"SS {year}"


def one_year_later(day: date) -> date:
    """The same calendar day one year on; 29 February becomes 28 February."""
    if day.month == 2 and day.day == 29:
        return date(day.year + 1, 2, 28)
    return date(day.year + 1, day.month, day.day)


@dataclass(frozen=True)
class SemesterSpan:
    """First and last semester a date can fall into. A date known only to
    the year spans three semesters (January lies in the previous winter
    semester); a date known to the month or day is exactly one semester."""

    first: int
    last: int

    def shifted(self, semesters: int) -> SemesterSpan:
        return SemesterSpan(self.first + semesters, self.last + semesters)

    @property
    def label(self) -> str:
        if self.first == self.last:
            return semester_label(self.first)
        return f"{semester_label(self.first)} bis {semester_label(self.last)}"


@dataclass(frozen=True)
class MembershipBasis:
    """The date membership is counted from, with its accuracy."""

    kind: BasisKind
    value: date
    accuracy: int

    @property
    def imprecise(self) -> bool:
        return self.accuracy == _YEAR_ONLY

    @property
    def span(self) -> SemesterSpan:
        if self.imprecise:
            return SemesterSpan(
                semester_of(date(self.value.year, 1, 1)),
                semester_of(date(self.value.year, 12, 31)),
            )
        single = semester_of(self.value)
        return SemesterSpan(single, single)

    def jubilee_span(self, semesters: int) -> SemesterSpan:
        """Semesters in which the N-semester jubilee falls: the basis
        semester is the first, so the N-th lies N - 1 semesters later."""
        return self.span.shifted(semesters - 1)

    @property
    def label(self) -> str:
        return format_fuzzy_date(self.value, self.accuracy)


def membership_basis(member: Member) -> MembershipBasis | None:
    """Reception date, else burschung date; a date of unknown accuracy (0)
    counts as missing."""
    candidates: tuple[tuple[BasisKind, date | None, int | None], ...] = (
        ("aufnahme", member.aufnahmedatum, member.aufnahmedatum_accuracy),
        ("burschung", member.burschungsdatum, member.burschungsdatum_accuracy),
    )
    for kind, value, accuracy in candidates:
        if value is not None and accuracy:
            return MembershipBasis(kind, value, accuracy)
    return None


@dataclass(frozen=True)
class JubileeBand:
    semesters: int
    name: str


@dataclass(frozen=True)
class PlanningWindow:
    """From the semester running today up to the semester running one year
    from today: every semester that is under way or begins within the next
    twelve months."""

    current: int
    horizon: int

    @classmethod
    def from_today(cls, today: date) -> PlanningWindow:
        return cls(semester_of(today), semester_of(one_year_later(today)))

    def is_upcoming(self, span: SemesterSpan) -> bool:
        return span.last >= self.current and span.first <= self.horizon

    def is_overdue(self, span: SemesterSpan) -> bool:
        return span.last < self.current


@dataclass(frozen=True)
class JubileeMember:
    id: uuid.UUID
    cn: str
    state_label: str | None


@dataclass(frozen=True)
class UpcomingJubileeBand:
    member: JubileeMember
    band: str
    semesters: int
    semester_label: str
    basis_kind: BasisKind
    basis_label: str
    imprecise: bool


@dataclass(frozen=True)
class OverdueJubileeBands:
    member: JubileeMember
    semesters: list[int]
    basis_kind: BasisKind
    basis_label: str
    imprecise: bool


@dataclass(frozen=True)
class JubileeBandReport:
    upcoming: list[UpcomingJubileeBand]
    overdue: list[OverdueJubileeBands]
    undated_count: int


def upcoming_bands(
    basis: MembershipBasis,
    bands: Sequence[JubileeBand],
    received: set[int],
    window: PlanningWindow,
) -> list[tuple[JubileeBand, SemesterSpan]]:
    """Bands not yet received whose jubilee semester lies in the window."""
    spans = ((band, basis.jubilee_span(band.semesters)) for band in bands)
    return [
        (band, span)
        for band, span in spans
        if band.semesters not in received and window.is_upcoming(span)
    ]


def overdue_semesters(
    basis: MembershipBasis,
    bands: Sequence[JubileeBand],
    received: set[int],
    window: PlanningWindow,
) -> list[int]:
    """Bands whose jubilee semester has passed, counting only those above the
    highest band received: a lower band missing below a received higher one
    was almost certainly presented and just never recorded."""
    highest_received = max(received, default=0)
    return [
        band.semesters
        for band in bands
        if band.semesters > highest_received
        and window.is_overdue(basis.jubilee_span(band.semesters))
    ]


def _jubilee_bands(db: Session) -> list[JubileeBand]:
    rows = db.execute(
        select(Badge.semesters, Badge.name)
        .where(Badge.group == BadgeGroup.JUBELBAND, Badge.semesters.is_not(None))
        .order_by(Badge.semesters)
    ).all()
    return [
        JubileeBand(semesters, name)
        for semesters, name in rows
        if semesters is not None
    ]


def _living_members(db: Session, org_id: str) -> Sequence[Member]:
    return (
        db.scalars(
            select(Member)
            .where(
                Member.org_id == org_id,
                Member.verstorben.is_(False),
                Member.entlassen.is_(False),
            )
            .options(selectinload(Member.member_badges))
        )
        .unique()
        .all()
    )


def _received_semesters(member: Member) -> set[int]:
    return {
        mb.badge.semesters
        for mb in member.member_badges
        if mb.badge.semesters is not None
    }


def _jubilee_member(member: Member) -> JubileeMember:
    state_label = member.state.label if member.state_id is not None else None
    return JubileeMember(id=member.id, cn=member.cn, state_label=state_label)


def _name_key(member: JubileeMember) -> str:
    return member.cn.casefold()


@dataclass
class _ReportBuilder:
    """Collects the report rows; each upcoming row keeps the first semester
    of its jubilee as sort key, because the labels do not sort in time
    order ("SS 2027" would come before "WS 2026/27")."""

    bands: list[JubileeBand]
    window: PlanningWindow
    upcoming: list[tuple[int, UpcomingJubileeBand]]
    overdue: list[OverdueJubileeBands]
    undated_count: int = 0

    def add(self, member: Member) -> None:
        basis = membership_basis(member)
        if basis is None:
            self.undated_count += 1
            return
        received = _received_semesters(member)
        person = _jubilee_member(member)
        for band, span in upcoming_bands(basis, self.bands, received, self.window):
            entry = UpcomingJubileeBand(
                member=person,
                band=band.name,
                semesters=band.semesters,
                semester_label=span.label,
                basis_kind=basis.kind,
                basis_label=basis.label,
                imprecise=basis.imprecise,
            )
            self.upcoming.append((span.first, entry))
        missing = overdue_semesters(basis, self.bands, received, self.window)
        if missing:
            self.overdue.append(
                OverdueJubileeBands(
                    member=person,
                    semesters=missing,
                    basis_kind=basis.kind,
                    basis_label=basis.label,
                    imprecise=basis.imprecise,
                )
            )


def get_jubilee_band_report(
    db: Session, org_id: str | None, today: date
) -> JubileeBandReport:
    """Jubilee bands of the living, not dismissed members of `org_id`: those
    due from the running semester to one year ahead, and those already
    overdue without being recorded. Sorted by semester, then by name."""
    if org_id is None:
        return JubileeBandReport(upcoming=[], overdue=[], undated_count=0)
    builder = _ReportBuilder(
        bands=_jubilee_bands(db),
        window=PlanningWindow.from_today(today),
        upcoming=[],
        overdue=[],
    )
    for member in _living_members(db, org_id):
        builder.add(member)
    upcoming = [
        entry
        for _first, entry in sorted(
            builder.upcoming,
            key=lambda row: (row[0], _name_key(row[1].member)),
        )
    ]
    overdue = sorted(builder.overdue, key=lambda entry: _name_key(entry.member))
    return JubileeBandReport(
        upcoming=upcoming,
        overdue=overdue,
        undated_count=builder.undated_count,
    )
