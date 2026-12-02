from datetime import timedelta

from app.core.ids import new_id, new_ulid
from tests.conftest import FIXED_NOW


def test_new_id_has_prefix_and_ulid_body() -> None:
    public_id = new_id("exp", FIXED_NOW)

    prefix, body = public_id.split("_")
    assert prefix == "exp"
    assert len(body) == 26
    assert set(body) <= set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")


def test_ulids_sort_by_time() -> None:
    earlier = new_ulid(FIXED_NOW)
    later = new_ulid(FIXED_NOW + timedelta(milliseconds=5))

    assert earlier[:10] < later[:10]


def test_ulids_are_unique_within_one_millisecond() -> None:
    ids = {new_ulid(FIXED_NOW) for _ in range(100)}

    assert len(ids) == 100
