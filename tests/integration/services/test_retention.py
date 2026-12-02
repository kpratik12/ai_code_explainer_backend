from datetime import timedelta

from sqlalchemy import text

from app.db.models import Feedback
from app.db.repositories.explanations import ExplanationRepository
from app.db.repositories.feedback import FeedbackRepository
from app.db.session import Database
from app.services.retention import RetentionService
from tests.conftest import FakeClock
from tests.factories import make_explanation, make_snippet

RETENTION_DAYS = 30
BATCH_SIZE = 2


async def _seed(database: Database, clock: FakeClock, *, age_days: int, count: int) -> None:
    created = clock.now() - timedelta(days=age_days)
    for index in range(count):
        at = created + timedelta(seconds=index)
        snippet = make_snippet(at)
        explanation = make_explanation(snippet, at)
        async with database.write_session() as session:
            ExplanationRepository(session).add(snippet, explanation)
            await session.flush()
            FeedbackRepository(session).add(
                Feedback(
                    id=f"fbk_{snippet.id}",
                    explanation_id=explanation.id,
                    session_id=None,
                    rating="up",
                    comment=None,
                    created_at=at,
                )
            )


_COUNT_QUERIES = {
    "snippets": text("SELECT count(*) FROM snippets"),
    "explanations": text("SELECT count(*) FROM explanations"),
    "feedback": text("SELECT count(*) FROM feedback"),
}


async def _count(database: Database, table: str) -> int:
    async with database.read_session() as session:
        return int((await session.execute(_COUNT_QUERIES[table])).scalar_one())


async def test_purge_deletes_only_expired_snippets_in_batches_and_cascades(
    database: Database, clock: FakeClock
) -> None:
    await _seed(database, clock, age_days=RETENTION_DAYS + 1, count=5)
    await _seed(database, clock, age_days=1, count=2)
    service = RetentionService(
        database, clock, retention_days=RETENTION_DAYS, batch_size=BATCH_SIZE
    )

    report = await service.purge_expired()
    await service.tidy(vacuum=True)

    assert report.deleted_snippets == 5
    assert report.batches == 3
    assert await _count(database, "snippets") == 2
    assert await _count(database, "explanations") == 2
    assert await _count(database, "feedback") == 2
