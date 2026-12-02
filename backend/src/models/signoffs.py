from uuid import uuid4

from psycopg.types.json import Jsonb

from src.enums import SignoffStatus


SUMMARY = ("id, run_id, observation_id, repairer_id, note, record_snapshot, "
           "status, created_at, voided_at")


def create(conn, run_id, observation_id, actor_id, note, snapshot):
    return conn.execute(
        f"""INSERT INTO signoffs(id,run_id,observation_id,repairer_id,note,record_snapshot,status)
        VALUES (%s,%s,%s,%s,%s,%s,'active')
        ON CONFLICT(run_id,observation_id) DO UPDATE
        SET status='active', voided_at=NULL, note=EXCLUDED.note, record_snapshot=EXCLUDED.record_snapshot
        RETURNING {SUMMARY}""",
        (uuid4(), run_id, observation_id, actor_id, note, Jsonb(snapshot)),
    ).fetchone()


def for_run(conn, run_id, status=None):
    clause = "WHERE run_id=%s"
    args = [run_id]
    if status is not None:
        clause += " AND status=%s"
        args.append(status.value if isinstance(status, SignoffStatus) else status)
    return conn.execute(
        f"SELECT {SUMMARY} FROM signoffs {clause} ORDER BY created_at,id", args
    ).fetchall()


def void_returned_segments(conn, run_id, returned_observation_ids):
    """A signed segment whose own swatch leaves loses its reading; it is voided.

    Sign-offs on segments that remain in the batch stay active and carry their
    original verification onto replacement reports through the lineage chain.
    """
    if not returned_observation_ids:
        return []
    return conn.execute(
        "UPDATE signoffs SET status='voided', voided_at=now() "
        "WHERE run_id=%s AND status='active' AND observation_id = ANY(%s) RETURNING id",
        (run_id, returned_observation_ids),
    ).fetchall()


def active_for_chain(conn, run_id):
    """Active sign-offs on this run and every withdrawn ancestor in its chain."""
    return conn.execute(
        """WITH RECURSIVE ancestors AS (
            SELECT withdrawn_run_id AS ancestor_id FROM run_lineage
            WHERE replacement_run_id=%s
            UNION ALL
            SELECT link.withdrawn_run_id FROM run_lineage link
            JOIN ancestors ON link.replacement_run_id=ancestors.ancestor_id
        )
        SELECT * FROM signoffs WHERE status='active' AND (
            run_id=%s OR run_id IN (SELECT ancestor_id FROM ancestors)
        ) ORDER BY created_at, id""",
        (run_id, run_id),
    ).fetchall()


def list_batch(conn, dataset_id=None, status=None, limit=30, offset=0):
    clauses = []
    args = []
    if dataset_id is not None:
        clauses.append("r.dataset_id=%s")
        args.append(dataset_id)
    if status is not None:
        clauses.append("s.status=%s")
        args.append(status.value if isinstance(status, SignoffStatus) else status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(
        f"""SELECT s.id, s.run_id, s.observation_id, s.note, s.record_snapshot,
        s.status, s.created_at, s.voided_at, u.username AS repairer, r.dataset_id
        FROM signoffs s JOIN users u ON u.id=s.repairer_id
        JOIN runs r ON r.id=s.run_id {where}
        ORDER BY s.created_at DESC, s.id DESC LIMIT %s OFFSET %s""",
        (*args, limit, offset),
    ).fetchall()
