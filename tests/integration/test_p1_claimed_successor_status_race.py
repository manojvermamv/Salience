"""Exercise status freshness while the claimed publication attempt is locked."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from salience.publication.repository import PublicationRepository
from test_p1_claimed_publication_successor_stage import _stage, held_publication, stage_database
from test_p1_production_policy_revocation import _wait_for_pg_lock, accounting, cycles, policy


def test_stage_denies_status_written_after_the_publication_attempt_lock(
    held_publication,
):
    case, opened, command = held_publication
    database = case["database"]
    attempt_id = case["publication_binding"].publication_attempt_id
    application_name = f"claimed-successor-status-{uuid4().hex}"
    repository = PublicationRepository(make_conninfo(database, application_name=application_name))

    def record_status():
        return asyncio.run(repository.record_status_event(
            publication_attempt_id=str(attempt_id), state="unknown", source="poll",
            safe_payload_hash="a" * 64,
        ))

    with ThreadPoolExecutor(max_workers=1) as executor:
        with psycopg.connect(database) as connection:
            connection.execute("SELECT id FROM publication_attempts WHERE id=%s FOR UPDATE", (attempt_id,))
            future = executor.submit(record_status)
            assert _wait_for_pg_lock(database, application_name)
            lock_held_at, = connection.execute("SELECT clock_timestamp()").fetchone()
        event = future.result(timeout=5)

    with psycopg.connect(database) as connection:
        created_at, = connection.execute(
            "SELECT created_at FROM publication_status_events WHERE id=%s", (event.id,),
        ).fetchone()
        assert created_at > lock_held_at
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="current publication evidence"):
            _stage(connection, opened.work_id, command)
