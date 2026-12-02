import pytest

from app.core.errors import ValidationError
from app.db.repositories.explanations import HistoryCursor
from app.services.history import decode_cursor, encode_cursor
from tests.conftest import FIXED_NOW


def test_cursor_round_trips() -> None:
    cursor = HistoryCursor(created_at=FIXED_NOW, snippet_id="snp_01ABC")

    token = encode_cursor(cursor)

    assert "=" not in token
    assert decode_cursor(token) == cursor


@pytest.mark.parametrize("token", ["%%%", "bm9zZXBhcmF0b3I", "MjAyNnxzbnA"])
def test_malformed_cursor_raises_validation_error(token: str) -> None:
    with pytest.raises(ValidationError):
        decode_cursor(token)
