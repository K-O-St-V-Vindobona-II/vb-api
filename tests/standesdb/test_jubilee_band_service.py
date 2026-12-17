"""Jubilee-band planning list: semester arithmetic and the report.

The reference day is 17 December 2026, inside WS 2026/27; one year later lies
in WS 2027/28, so the planning window covers WS 2026/27, SS 2027 and
WS 2027/28."""

from datetime import date

import pytest

from app.models.badge import Badge
from app.models.member import Member
from app.models.member_badge import MemberBadge
from app.models.org import Org
from app.models.state import State
from app.services.jubilee_band_service import (
    MembershipBasis,
    get_jubilee_band_report,
    membership_basis,
    one_year_later,
    semester_label,
    semester_of,
)

TODAY = date(2026, 12, 17)
DAY = 3
MONTH = 2
YEAR = 1


def _seed(db):
    db.add_all(
        [
            Org(id="vbw", label="VBW", sort_order=1),
            Org(id="vbn", label="VBN", sort_order=2),
            State(id="up", label="Urphilister", sort_order=1),
        ]
    )
    db.add_all(
        [
            Badge(name=f"{n}-Semester-Jubelband", group="jubelband", semesters=n)
            for n in (50, 75, 100, 120)
        ]
    )
    db.add(Badge(name="Dankesband", group="ehrenzeichen"))
    db.commit()


def _member(
    db,
    nachname="Muster",
    *,
    aufnahme=None,
    aufnahme_accuracy=DAY,
    burschung=None,
    burschung_accuracy=DAY,
    org_id="vbw",
    verstorben=False,
    entlassen=False,
):
    member = Member(
        vorname="Max",
        nachname=nachname,
        org_id=org_id,
        state_id="up",
        aufnahmedatum=aufnahme,
        aufnahmedatum_accuracy=aufnahme_accuracy,
        burschungsdatum=burschung,
        burschungsdatum_accuracy=burschung_accuracy,
        verstorben=verstorben,
        entlassen=entlassen,
    )
    db.add(member)
    db.commit()
    return member


def _give(db, member, semesters):
    band = db.query(Badge).filter_by(semesters=semesters).one()
    db.add(MemberBadge(member_id=member.id, badge_id=band.id))
    db.commit()


def _report(db, org_id="vbw", today=TODAY):
    db.expire_all()
    return get_jubilee_band_report(db, org_id, today)


def _upcoming(db, **kwargs):
    return [
        (e.member.cn, e.semesters, e.semester_label)
        for e in _report(db, **kwargs).upcoming
    ]


def _overdue(db, **kwargs):
    return [(e.member.cn, e.semesters) for e in _report(db, **kwargs).overdue]


class TestSemesterArithmetic:
    @pytest.mark.parametrize(
        ("day", "label"),
        [
            (date(2027, 1, 31), "WS 2026/27"),
            (date(2027, 2, 1), "SS 2027"),
            (date(2027, 7, 31), "SS 2027"),
            (date(2027, 8, 1), "WS 2027/28"),
            (date(2027, 12, 31), "WS 2027/28"),
            (date(1999, 10, 1), "WS 1999/00"),
        ],
    )
    def test_the_semester_of_a_day_follows_the_roles_list_boundaries(self, day, label):
        assert semester_label(semester_of(day)) == label

    def test_consecutive_semesters_alternate_summer_and_winter(self):
        summer = semester_of(date(2027, 3, 1))

        assert semester_label(summer + 1) == "WS 2027/28"
        assert semester_label(summer + 2) == "SS 2028"

    def test_reception_in_october_1976_reaches_50_semesters_in_ss_2001(self):
        basis = MembershipBasis("aufnahme", date(1976, 10, 15), DAY)

        assert basis.jubilee_span(50).label == "SS 2001"

    def test_a_year_only_date_spans_the_three_semesters_of_that_year(self):
        basis = MembershipBasis("aufnahme", date(1976, 1, 1), YEAR)

        assert basis.imprecise
        assert basis.span.label == "WS 1975/76 bis WS 1976/77"
        assert basis.jubilee_span(50).label == "SS 2000 bis SS 2001"

    def test_a_month_date_names_exactly_one_semester(self):
        basis = MembershipBasis("aufnahme", date(1976, 7, 1), MONTH)

        assert not basis.imprecise
        assert basis.span.label == "SS 1976"
        assert basis.label == "Juli 1976"

    def test_one_year_later_keeps_the_calendar_day(self):
        assert one_year_later(date(2026, 12, 17)) == date(2027, 12, 17)

    def test_one_year_after_a_leap_day_is_28_february(self):
        assert one_year_later(date(2028, 2, 29)) == date(2029, 2, 28)


class TestMembershipBasis:
    def test_the_reception_date_comes_first(self):
        member = Member(
            aufnahmedatum=date(2000, 10, 1),
            aufnahmedatum_accuracy=DAY,
            burschungsdatum=date(2001, 11, 1),
            burschungsdatum_accuracy=DAY,
        )

        assert membership_basis(member) == MembershipBasis(
            "aufnahme", date(2000, 10, 1), DAY
        )

    @pytest.mark.parametrize(
        ("aufnahme", "accuracy"),
        [(None, DAY), (date(2000, 10, 1), 0), (date(2000, 10, 1), None)],
    )
    def test_the_burschung_date_stands_in_for_a_missing_or_unknown_reception(
        self, aufnahme, accuracy
    ):
        member = Member(
            aufnahmedatum=aufnahme,
            aufnahmedatum_accuracy=accuracy,
            burschungsdatum=date(2001, 11, 1),
            burschungsdatum_accuracy=MONTH,
        )

        assert membership_basis(member) == MembershipBasis(
            "burschung", date(2001, 11, 1), MONTH
        )

    def test_without_any_usable_date_there_is_no_basis(self):
        member = Member(
            aufnahmedatum=None,
            burschungsdatum=date(2001, 11, 1),
            burschungsdatum_accuracy=0,
        )

        assert membership_basis(member) is None


class TestUpcoming:
    def test_a_band_due_next_summer_is_listed_with_its_details(self, db_session):
        _seed(db_session)
        member = _member(db_session, aufnahme=date(2002, 10, 15))

        (entry,) = _report(db_session).upcoming

        assert entry.member.id == member.id
        assert entry.member.cn == "Max Muster"
        assert entry.member.state_label == "Urphilister"
        assert entry.band == "50-Semester-Jubelband"
        assert entry.semesters == 50
        assert entry.semester_label == "SS 2027"
        assert entry.basis_kind == "aufnahme"
        assert entry.basis_label == "15. Oktober 2002"
        assert entry.imprecise is False

    def test_a_band_due_in_the_running_semester_is_upcoming(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(2002, 3, 1))

        assert _upcoming(db_session) == [("Max Muster", 50, "WS 2026/27")]
        assert _overdue(db_session) == []

    def test_the_semester_running_one_year_from_today_is_still_upcoming(
        self, db_session
    ):
        _seed(db_session)
        _member(db_session, aufnahme=date(2003, 5, 1))

        assert _upcoming(db_session) == [("Max Muster", 50, "WS 2027/28")]

    def test_a_semester_beginning_more_than_a_year_ahead_is_not_listed(
        self, db_session
    ):
        _seed(db_session)
        _member(db_session, aufnahme=date(2003, 9, 1))

        report = _report(db_session)

        assert report.upcoming == []
        assert report.overdue == []

    def test_a_band_already_received_is_not_listed(self, db_session):
        _seed(db_session)
        member = _member(db_session, aufnahme=date(2002, 10, 15))
        _give(db_session, member, 50)

        assert _upcoming(db_session) == []

    def test_the_burschung_date_is_used_without_a_reception_date(self, db_session):
        _seed(db_session)
        _member(db_session, burschung=date(2002, 10, 15))

        (entry,) = _report(db_session).upcoming

        assert entry.basis_kind == "burschung"
        assert entry.semester_label == "SS 2027"

    def test_a_year_only_date_is_listed_as_an_imprecise_span(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(2002, 1, 1), aufnahme_accuracy=YEAR)

        (entry,) = _report(db_session).upcoming

        assert entry.semester_label == "SS 2026 bis SS 2027"
        assert entry.basis_label == "2002"
        assert entry.imprecise is True

    def test_badges_outside_the_jubilee_group_are_ignored(self, db_session):
        _seed(db_session)
        member = _member(db_session, aufnahme=date(2002, 10, 15))
        thanks = db_session.query(Badge).filter_by(name="Dankesband").one()
        db_session.add(MemberBadge(member_id=member.id, badge_id=thanks.id))
        db_session.commit()

        assert _upcoming(db_session) == [("Max Muster", 50, "SS 2027")]

    def test_rows_are_sorted_by_semester_in_time_order_then_by_name(self, db_session):
        _seed(db_session)
        _member(db_session, "Zeller", aufnahme=date(2002, 10, 15))
        _member(db_session, "Adler", aufnahme=date(2002, 10, 15))
        _member(db_session, "Berger", aufnahme=date(2002, 3, 1))

        assert _upcoming(db_session) == [
            ("Max Berger", 50, "WS 2026/27"),
            ("Max Adler", 50, "SS 2027"),
            ("Max Zeller", 50, "SS 2027"),
        ]


class TestOverdue:
    def test_a_passed_jubilee_without_band_is_overdue(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(2001, 10, 1))

        assert _overdue(db_session) == [("Max Muster", [50])]
        assert _upcoming(db_session) == []

    def test_a_member_can_be_overdue_and_upcoming_at_once(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(1990, 3, 1))

        assert _overdue(db_session) == [("Max Muster", [50])]
        assert _upcoming(db_session) == [("Max Muster", 75, "SS 2027")]

    def test_a_received_band_is_not_overdue(self, db_session):
        _seed(db_session)
        member = _member(db_session, aufnahme=date(1990, 3, 1))
        _give(db_session, member, 50)

        assert _overdue(db_session) == []

    def test_only_bands_above_the_highest_received_are_overdue(self, db_session):
        _seed(db_session)
        member = _member(db_session, aufnahme=date(1960, 3, 1))
        _give(db_session, member, 100)

        assert _overdue(db_session) == [("Max Muster", [120])]

    def test_all_missing_bands_of_a_member_share_one_row(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(1960, 3, 1))

        assert _overdue(db_session) == [("Max Muster", [50, 75, 100, 120])]

    def test_overdue_rows_are_sorted_by_name(self, db_session):
        _seed(db_session)
        _member(db_session, "Zeller", aufnahme=date(2001, 10, 1))
        _member(db_session, "Adler", aufnahme=date(2001, 10, 1))

        assert [cn for cn, _ in _overdue(db_session)] == ["Max Adler", "Max Zeller"]


class TestWhoIsIncluded:
    @pytest.mark.parametrize(
        "status", [{"verstorben": True}, {"entlassen": True}, {"org_id": "vbn"}]
    )
    def test_deceased_dismissed_and_other_organisations_are_left_out(
        self, db_session, status
    ):
        _seed(db_session)
        _member(db_session, aufnahme=date(2002, 10, 15), **status)

        report = _report(db_session)

        assert report.upcoming == []
        assert report.undated_count == 0

    def test_members_without_any_date_are_counted(self, db_session):
        _seed(db_session)
        _member(db_session, "Ohne")
        _member(db_session, "Unbekannt", aufnahme=date(2000, 1, 1), aufnahme_accuracy=0)
        _member(db_session, aufnahme=date(2002, 10, 15))

        report = _report(db_session)

        assert report.undated_count == 2
        assert len(report.upcoming) == 1

    def test_a_caller_without_organisation_gets_an_empty_report(self, db_session):
        _seed(db_session)
        _member(db_session, aufnahme=date(2002, 10, 15))

        report = _report(db_session, org_id=None)

        assert report.upcoming == []
        assert report.overdue == []
        assert report.undated_count == 0


def test_query_count_does_not_grow_with_members(db_session, count_queries):
    _seed(db_session)
    member = _member(db_session, "Eins", aufnahme=date(1990, 3, 1))
    _give(db_session, member, 50)
    db_session.expire_all()
    with count_queries() as few:
        get_jubilee_band_report(db_session, "vbw", TODAY)

    for index in range(5):
        extra = _member(db_session, f"Mehr{index}", aufnahme=date(1960, 3, 1))
        _give(db_session, extra, 50)
    db_session.expire_all()
    with count_queries() as many:
        get_jubilee_band_report(db_session, "vbw", TODAY)

    assert many.count == few.count
    # Bands, members, and all members' badges in one go, plus the SAVEPOINT
    # the per-test transaction opens on first use.
    assert many.count <= 4
