from uuid import uuid4

from src.enums import SwatchStatus


SWATCH_SUMMARY = "id, dataset_id, observation_id, status, note, created_at, returned_at"


def register(conn, dataset_id, observation_id, actor_id, note):
    return conn.execute(
        f"""INSERT INTO loan_swatches(id,dataset_id,observation_id,registered_by,note,status)
        VALUES (%s,%s,%s,%s,%s,'on_loan')
        ON CONFLICT(dataset_id,observation_id) DO UPDATE
        SET note=EXCLUDED.note
        WHERE loan_swatches.status='on_loan'
        RETURNING {SWATCH_SUMMARY}""",
        (uuid4(), dataset_id, observation_id, actor_id, note),
    ).fetchone()


def for_dataset(conn, dataset_id, status=None, lock=False):
    clause = "WHERE dataset_id=%s"
    args = [dataset_id]
    if status is not None:
        clause += " AND status=%s"
        args.append(status.value if isinstance(status, SwatchStatus) else status)
    # Deterministic lock ordering keeps concurrent return / sign-off transactions
    # serializable in confirmation order instead of deadlocking on row locks.
    order = " ORDER BY observation_id" + (" FOR UPDATE" if lock else "")
    return conn.execute(
        f"SELECT {SWATCH_SUMMARY} FROM loan_swatches {clause}{order}", args
    ).fetchall()


def by_observations(conn, dataset_id, observation_ids, lock=False):
    if not observation_ids:
        return []
    order = " ORDER BY observation_id" + (" FOR UPDATE" if lock else "")
    return conn.execute(
        f"SELECT {SWATCH_SUMMARY} FROM loan_swatches WHERE dataset_id=%s "
        f"AND observation_id = ANY(%s){order}",
        (dataset_id, observation_ids),
    ).fetchall()


def mark_returned(conn, swatch_id, actor_id):
    return conn.execute(
        """UPDATE loan_swatches SET status='returned', returned_at=now(), returned_by=%s
        WHERE id=%s AND status='on_loan' RETURNING id, dataset_id, observation_id""",
        (actor_id, swatch_id),
    ).fetchone()


def returned_existing(conn, dataset_id):
    """Returned swatches whose readings must be excluded from any new calculation."""
    return conn.execute(
        "SELECT observation_id FROM loan_swatches WHERE dataset_id=%s AND status='returned'",
        (dataset_id,),
    ).fetchall()


def has_pending_chain(conn):
    """Gate: a returned swatch still has a withdrawn report without an approved successor."""
    return conn.execute(
        """SELECT 1 FROM run_lineage l
        JOIN loan_swatches s ON s.id = ANY(l.returned_swatch_ids)
        WHERE s.status='returned' AND l.closed_at IS NULL LIMIT 1"""
    ).fetchone() is not None
