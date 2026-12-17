import uuid
from datetime import UTC, date, datetime

import pytest

from app.models.badge import Badge
from app.models.contact import Contact
from app.models.key import Key
from app.models.member import Member
from app.models.member_badge import MemberBadge
from app.models.member_key import MemberKey
from app.models.member_role import MemberRole
from app.models.org import Org
from app.models.role import Role
from app.models.standesdb_image import StandesdbImage
from app.models.state import State


@pytest.fixture(autouse=True)
def _seed_vbw_org(db_session):
    """Most Member fixtures below reference org_id="vbw"."""
    db_session.add(Org(id="vbw", label="VBW", sort_order=1))
    db_session.commit()


def test_org_model(db_session):
    """Org reference data can be read."""
    org = Org(id="test", label="Testorg", sort_order=1)
    db_session.add(org)
    db_session.commit()

    loaded = db_session.get(Org, "test")
    assert loaded.label == "Testorg"
    assert loaded.sort_order == 1


def test_state_model(db_session):
    """State reference data can be read."""
    state = State(id="fu", label="Fux", sort_order=1)
    db_session.add(state)
    db_session.commit()

    loaded = db_session.get(State, "fu")
    assert loaded.label == "Fux"


def test_badge_model(db_session):
    """Badge reference data can be read."""
    badge = Badge(name="Fuxenband", group="jubelband", semesters=50, sort_order=1)
    db_session.add(badge)
    db_session.commit()

    loaded = db_session.get(Badge, badge.id)
    assert loaded.name == "Fuxenband"
    assert loaded.group == "jubelband"


def test_key_model(db_session):
    """Key reference data can be read."""
    key = Key(name="Haustorschlüssel")
    db_session.add(key)
    db_session.commit()

    loaded = db_session.get(Key, key.id)
    assert loaded.name == "Haustorschlüssel"


def test_member_cn_active(db_session):
    """Active member cn includes 'v/o'."""
    member = Member(
        email="cn@test.at",
        vorname="Max",
        nachname="Muster",
        couleurname="Maxl",
        org_id="vbw",
        entlassen=False,
        verstorben=False,
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn == "Max Muster v/o Maxl"


def test_member_cn_dismissed(db_session):
    """Dismissed member cn uses 'wl.' instead of 'v/o'."""
    member = Member(
        email="wl@test.at",
        vorname="Hans",
        nachname="Alt",
        couleurname="Hansi",
        org_id="vbw",
        entlassen=True,
        verstorben=False,
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn == "Hans Alt wl. Hansi"


def test_member_cn_deceased(db_session):
    """Deceased member cn uses 'wl.'."""
    member = Member(
        email="dead@test.at",
        vorname="Fritz",
        nachname="Meier",
        couleurname="Fritzi",
        org_id="vbw",
        entlassen=False,
        verstorben=True,
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn == "Fritz Meier wl. Fritzi"


def test_member_cn_couleurname_only(db_session):
    """Member with only couleurname."""
    member = Member(
        email="nur@test.at",
        couleurname="Maxl",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn == "Maxl"


def test_member_cn_no_couleurname(db_session):
    """Member without couleurname."""
    member = Member(
        email="kein@test.at",
        vorname="Max",
        nachname="Muster",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn == "Max Muster"


def test_member_cn_full(db_session):
    """cn_full includes titles."""
    member = Member(
        email="full@test.at",
        vortitel="Dr.",
        vorname="Max",
        nachname="Muster",
        nachtitel="MBA",
        couleurname="Maxl",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    assert member.cn_full == "Dr. Max Muster MBA v/o Maxl"


def test_member_parent_child(db_session):
    """Self-referencing parent/children relationship."""
    parent = Member(
        email="parent@test.at",
        vorname="Vater",
        nachname="Test",
        org_id="vbw",
    )
    db_session.add(parent)
    db_session.commit()

    child = Member(
        email="child@test.at",
        vorname="Kind",
        nachname="Test",
        org_id="vbw",
        parent_id=parent.id,
    )
    db_session.add(child)
    db_session.commit()

    db_session.refresh(parent)
    assert len(parent.children) == 1
    assert parent.children[0].vorname == "Kind"
    assert child.parent.vorname == "Vater"


def test_member_fuzzy_dates(db_session):
    """Fuzzy dates store correctly with accuracy."""
    member = Member(
        email="fuzzy@test.at",
        vorname="Fuzzy",
        nachname="Test",
        org_id="vbw",
        geburtsdatum=date(1990, 3, 15),
        geburtsdatum_accuracy=3,
        aufnahmedatum=date(2010, 10, 1),
        aufnahmedatum_accuracy=2,
    )
    db_session.add(member)
    db_session.commit()

    db_session.refresh(member)
    assert member.geburtsdatum == date(1990, 3, 15)
    assert member.geburtsdatum_accuracy == 3
    assert member.aufnahmedatum == date(2010, 10, 1)
    assert member.aufnahmedatum_accuracy == 2


def test_member_role_relationship(db_session):
    """Member roles with startdate/enddate."""
    role = Role(id="testrole", group="funktion", label="Test")
    db_session.add(role)

    member = Member(
        email="roles@test.at",
        vorname="Role",
        nachname="Test",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    mr = MemberRole(
        member_id=member.id,
        role_id="testrole",
        startdate=date(2020, 1, 1),
        enddate=None,
    )
    db_session.add(mr)
    db_session.commit()

    db_session.refresh(member)
    assert len(member.member_roles) == 1
    assert member.member_roles[0].role.label == "Test"
    assert member.member_roles[0].enddate is None


def test_member_badge_relationship(db_session):
    """Member badges with presentation date."""
    badge = Badge(name="Testband", group="jubelband", semesters=50)
    db_session.add(badge)

    member = Member(
        email="badge@test.at",
        vorname="Badge",
        nachname="Test",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    mb = MemberBadge(
        member_id=member.id,
        badge_id=badge.id,
        presentationdate=date(2023, 6, 15),
        presentationdate_accuracy=3,
    )
    db_session.add(mb)
    db_session.commit()

    db_session.refresh(member)
    assert len(member.member_badges) == 1
    assert member.member_badges[0].badge.name == "Testband"
    assert member.member_badges[0].presentationdate == (date(2023, 6, 15))


def test_member_key_relationship(db_session):
    """Member keys with presentation date."""
    key = Key(name="Testschlüssel")
    db_session.add(key)

    member = Member(
        email="key@test.at",
        vorname="Key",
        nachname="Test",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    mk = MemberKey(
        member_id=member.id,
        key_id=key.id,
        presentationdate=date(2023, 1, 1),
        presentationdate_accuracy=1,
    )
    db_session.add(mk)
    db_session.commit()

    db_session.refresh(member)
    assert len(member.member_keys) == 1
    assert member.member_keys[0].key.name == "Testschlüssel"


def test_contact_model(db_session):
    """Contact CRUD with cn property."""
    contact = Contact(
        kontakttyp="person",
        name="Verein XYZ",
        couleurname="VXY",
        zustellungen=True,
    )
    db_session.add(contact)
    db_session.commit()

    loaded = db_session.get(Contact, contact.id)
    assert loaded.cn == "Verein XYZ v/o VXY"
    assert loaded.kontakttyp == "person"
    assert loaded.zustellungen is True


def test_contact_cn_without_couleurname(db_session):
    """Contact cn without couleurname."""
    contact = Contact(
        kontakttyp="organisation",
        name="Firma ABC",
    )
    db_session.add(contact)
    db_session.commit()

    assert contact.cn == "Firma ABC"


def test_standesdb_image_model(db_session):
    """StandesdbImage stores metadata correctly."""
    member = Member(vorname="Test", nachname="User")
    db_session.add(member)
    db_session.commit()

    img = StandesdbImage(
        owner_member_id=member.id,
        sha256_hash="abc123",
        type="image/jpeg",
        extension="jpeg",
        size=12345,
        width=800,
        height=600,
        description="Testbild",
        is_default=True,
    )
    db_session.add(img)
    db_session.commit()

    loaded = db_session.get(StandesdbImage, img.id)
    assert loaded.owner_type == "member"
    assert loaded.type == "image/jpeg"
    assert loaded.is_default is True
    assert loaded.deleted_at is None


class TestStandesdbImageIdDefault:
    """Guards StandesdbImage's own UUID primary key: id is generated
    exclusively by the database's uuidv7() server_default, not by any
    Python-side default - same guard as every other
    Final-Cutover table's primary key in this series."""

    def test_id_defaults_to_a_valid_uuid7(self, db_session):
        member = Member(vorname="Test", nachname="User")
        db_session.add(member)
        db_session.commit()

        img = StandesdbImage(owner_member_id=member.id, sha256_hash="uuid7test")
        db_session.add(img)
        db_session.flush()

        assert isinstance(img.id, uuid.UUID)
        assert img.id.version == 7


def test_member_default_image(db_session):
    """default_image returns the default or oldest."""
    member = Member(
        email="img@test.at",
        vorname="Img",
        nachname="Test",
        org_id="vbw",
    )
    db_session.add(member)
    db_session.commit()

    assert member.default_image is None

    img1 = StandesdbImage(
        owner_member_id=member.id,
        sha256_hash="hash1",
        is_default=False,
    )
    img2 = StandesdbImage(
        owner_member_id=member.id,
        sha256_hash="hash2",
        is_default=True,
    )
    db_session.add_all([img1, img2])
    db_session.commit()
    db_session.refresh(member)

    assert member.default_image == img2.id


def test_contact_default_image(db_session):
    """default_image returns the default one, else the first remaining one."""
    contact = Contact(kontakttyp="person", name="Img Contact")
    db_session.add(contact)
    db_session.commit()

    assert contact.default_image is None

    img1 = StandesdbImage(
        owner_contact_id=contact.id, sha256_hash="chash1", is_default=False
    )
    img2 = StandesdbImage(
        owner_contact_id=contact.id, sha256_hash="chash2", is_default=True
    )
    db_session.add_all([img1, img2])
    db_session.commit()
    db_session.refresh(contact)

    assert contact.default_image == img2.id


class TestContactIdDefault:
    """id has no Python-side default anymore; this only passes because
    the id column's uuidv7() server_default actually fires on INSERT."""

    def test_id_defaults_to_a_valid_uuid7(self, db_session):
        contact = Contact(kontakttyp="person", name="Final Cutover Guard")
        db_session.add(contact)
        db_session.flush()

        assert isinstance(contact.id, uuid.UUID)
        assert contact.id.version == 7


class TestBadgeIdUuidDefault:
    """Guards the UUID-PK migration's Final-Cutover assumption (see
    03c2395ca34e_archive_store_items_badges_keys_final_.py): id is
    generated exclusively by the database's uuidv7() server_default, not
    by any Python-side default."""

    def test_id_defaults_to_a_valid_uuid7(self, db_session):
        badge = Badge(name="Final-Cutover Guard")
        db_session.add(badge)
        db_session.flush()

        assert isinstance(badge.id, uuid.UUID)
        assert badge.id.version == 7


class TestKeyIdUuidDefault:
    """Same guard as TestBadgeIdUuidDefault, for keys."""

    def test_id_defaults_to_a_valid_uuid7(self, db_session):
        key = Key(name="Final-Cutover Guard")
        db_session.add(key)
        db_session.flush()

        assert isinstance(key.id, uuid.UUID)
        assert key.id.version == 7


class TestContactDisplayName:
    """Derived values of a contact; no row is needed, so none is stored."""

    def test_name_and_couleurname_are_joined(self):
        contact = Contact(name="Muster", couleurname="Fuchs")

        assert contact.cn == "Muster v/o Fuchs"

    def test_couleurname_alone_is_used_when_there_is_no_name(self):
        contact = Contact(name=None, couleurname="Fuchs")

        assert contact.cn == "Fuchs"

    def test_surplus_whitespace_is_collapsed(self):
        contact = Contact(name="  Muster   Verlag ", couleurname=None)

        assert contact.cn == "Muster Verlag"


class TestContactDefaultImage:
    @staticmethod
    def _contact_with(*images: StandesdbImage) -> Contact:
        contact = Contact(name="Muster")
        contact.images.extend(images)
        return contact

    @staticmethod
    def _image(*, is_default: bool, deleted: bool = False) -> StandesdbImage:
        return StandesdbImage(
            id=uuid.uuid4(),
            is_default=is_default,
            deleted_at=datetime.now(UTC) if deleted else None,
        )

    def test_a_contact_without_images_has_no_default_image(self):
        assert Contact(name="Muster").default_image is None

    def test_the_marked_default_wins_over_an_earlier_image(self):
        other = self._image(is_default=False)
        marked = self._image(is_default=True)

        assert self._contact_with(other, marked).default_image == marked.id

    def test_without_a_marked_default_the_first_live_image_is_used(self):
        removed = self._image(is_default=False, deleted=True)
        first_live = self._image(is_default=False)
        second_live = self._image(is_default=False)

        contact = self._contact_with(removed, first_live, second_live)

        assert contact.default_image == first_live.id

    def test_a_removed_default_image_is_not_used(self):
        removed_default = self._image(is_default=True, deleted=True)

        assert self._contact_with(removed_default).default_image is None


class TestStandesdbImageOwner:
    def test_the_owner_is_the_member_or_the_contact_that_is_set(self):
        member_id, contact_id = uuid.uuid4(), uuid.uuid4()

        member_image = StandesdbImage(owner_member_id=member_id)
        contact_image = StandesdbImage(owner_contact_id=contact_id)

        assert (member_image.owner_type, member_image.owner_id) == ("member", member_id)
        assert (contact_image.owner_type, contact_image.owner_id) == (
            "contact",
            contact_id,
        )

    def test_an_image_without_any_owner_is_refused_as_inconsistent(self):
        with pytest.raises(ValueError, match="exclusive-arc CHECK"):
            _ = StandesdbImage().owner_id
