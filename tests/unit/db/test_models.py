from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.dialects import sqlite

from app.db.models import UTCDateTime
from tests.conftest import FIXED_NOW

DIALECT = sqlite.dialect()


def test_utc_datetime_round_trips_as_fixed_width_utc_text() -> None:
    column_type = UTCDateTime()
    plus_two = FIXED_NOW.astimezone(timezone(timedelta(hours=2)))

    stored = column_type.process_bind_param(plus_two, DIALECT)
    loaded = column_type.process_result_value(stored, DIALECT)

    assert stored == "2026-01-15T12:00:00.000000Z"
    assert loaded == FIXED_NOW


def test_utc_datetime_rejects_naive_values() -> None:
    with pytest.raises(ValueError, match="Naive"):
        UTCDateTime().process_bind_param(datetime(2026, 1, 1), DIALECT)


def test_utc_datetime_passes_none_through() -> None:
    column_type = UTCDateTime()

    assert column_type.process_bind_param(None, DIALECT) is None
    assert column_type.process_result_value(None, DIALECT) is None
    assert column_type.python_type is datetime
    assert column_type.process_literal_param(FIXED_NOW, DIALECT) == "2026-01-15T12:00:00.000000Z"
