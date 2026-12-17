"""Tests for GET /api/standesdb/jubilee-bands - the jubilee-band planning list."""

from datetime import date
from unittest.mock import patch

import bcrypt

from app.models.badge import Badge
from app.models.member import Member
from app.models.member_role import MemberRole
from app.models.org import Org
from app.models.role import Role
from app.models.state import State
from app.services.auth_service import create_user_session

URL = "/api/standesdb/jubilee-bands"
TODAY = date(2026, 12, 17)


def _seed(db):
    db.add_all(
        [
            Org(id="vbw", label="VBW", sort_order=1),
            Org(id="vbn", label="VBN", sort_order=2),
            State(id="up", label="Urphilister", sort_order=1),
            Role(id="x", group="chc", label="Senior", sort_order=0),
            Role(id="barwart", group="funktion", label="Barwart", sort_order=1),
            Badge(name="50-Semester-Jubelband", group="jubelband", semesters=50),
        ]
    )
    db.commit()


def _login(db, org_id="vbw", role_id="x"):
    hashed = bcrypt.hashpw(b"pw", bcrypt.gensalt()).decode()
    user = Member(
        email=f"user@{org_id}.at",
        auth_password=hashed,
        auth_locked=False,
        vorname="Test",
        nachname="User",
        org_id=org_id,
    )
    db.add(user)
    db.commit()
    db.add(
        MemberRole(
            member_id=user.id,
            role_id=role_id,
            startdate=date(2000, 1, 1),
            enddate=None,
        )
    )
    db.commit()
    token, _, _ = create_user_session(db, user)
    return {"Authorization": f"Bearer {token}"}


def _jubilarian(db, nachname, org_id):
    db.add(
        Member(
            vorname="Max",
            nachname=nachname,
            org_id=org_id,
            state_id="up",
            aufnahmedatum=date(2002, 10, 15),
            aufnahmedatum_accuracy=3,
        )
    )
    db.commit()


def _get(client, headers):
    with patch("app.api.router_includes.standesdb.local_today", return_value=TODAY):
        return client.get(URL, headers=headers)


class TestJubileeBandsEndpoint:
    def test_requires_auth(self, client, db_session):
        assert client.get(URL).status_code == 401

    def test_requires_the_jubilee_bands_permission(self, client, db_session):
        _seed(db_session)
        headers = _login(db_session, role_id="barwart")

        assert _get(client, headers).status_code == 403

    def test_lists_the_bands_of_the_callers_organisation(self, client, db_session):
        _seed(db_session)
        headers = _login(db_session)
        _jubilarian(db_session, "Wiener", "vbw")
        _jubilarian(db_session, "Andere", "vbn")

        resp = _get(client, headers)

        assert resp.status_code == 200
        body = resp.json()
        assert body["overdue"] == []
        assert body["undated_count"] == 1  # the caller has no reception date
        (entry,) = body["upcoming"]
        assert entry["member"]["cn"] == "Max Wiener"
        assert entry["member"]["state_label"] == "Urphilister"
        assert entry["band"] == "50-Semester-Jubelband"
        assert entry["semesters"] == 50
        assert entry["semester_label"] == "SS 2027"
        assert entry["basis_kind"] == "aufnahme"
        assert entry["basis_label"] == "15. Oktober 2002"
        assert entry["imprecise"] is False

    def test_a_vbn_caller_sees_only_vbn_members(self, client, db_session):
        _seed(db_session)
        headers = _login(db_session, org_id="vbn")
        _jubilarian(db_session, "Wiener", "vbw")
        _jubilarian(db_session, "Andere", "vbn")

        body = _get(client, headers).json()

        assert [e["member"]["cn"] for e in body["upcoming"]] == ["Max Andere"]
