"""Repair-station sign-offs freeze the original single-run verification.

A signed segment is verified against the report it was signed on. Even when a
later recomputation changes its verdict, the release keeps the original repeat
channel (re-check channel) and over-limit conclusion alongside the new numbers.
"""
from src.database import pool
from src.enums import RunState
from src.errors import Problem
from src.models import audit, datasets, loan_swatches, runs, signoffs


def _record_map(run):
    if not run.get("report"):
        return {}
    return {row["id"]: row for row in run["report"]["artifact"]["records"]}


def sign(run_id, data, actor_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if run["state"] == RunState.WITHDRAWN:
            raise Problem(409, "run_withdrawn",
                          "This report was withdrawn after its loaned swatches were returned.")
        if run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "run_not_complete", "Sign-off requires a successful run.")
        records = _record_map(run)
        if data.observation_id not in records:
            raise Problem(404, "segment_missing",
                          "That segment is not part of this run's report.")
        # Fixed lock ordering shared with swatch returns: swatches first, then
        # the run. Concurrent confirmations therefore serialize in confirmation
        # order instead of deadlocking.
        loan_swatches.by_observations(
            conn, run["dataset_id"], [data.observation_id], lock=True
        )
        # Re-read both under the run lock after acquiring the swatch lock, so a
        # concurrent return that committed in between cannot be overwritten.
        run = runs.retrieve(conn, run_id, lock=True)
        if run["state"] == RunState.WITHDRAWN:
            raise Problem(409, "run_withdrawn",
                          "This report was withdrawn after its loaned swatches were returned.")
        swatches = loan_swatches.by_observations(
            conn, run["dataset_id"], [data.observation_id]
        )
        if any(row["status"] == "returned" for row in swatches):
            raise Problem(409, "swatch_returned",
                          "The swatch behind this segment was returned; sign off on the replacement report.")
        snapshot = dict(records[data.observation_id])
        item = signoffs.create(conn, run_id, data.observation_id, actor_id, data.note, snapshot)
        audit.record(conn, actor_id, "signoff.created", run_id,
                     {"observation_id": data.observation_id})
    return _with_repairer(item)


def _with_repairer(item):
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT u.username AS repairer FROM signoffs s JOIN users u ON u.id=s.repairer_id "
            "WHERE s.id=%s", (item["id"],),
        ).fetchone()
    return {**item, "repairer": row["repairer"] if row else None, "dataset_id": None}


def list_for_run(run_id):
    with pool.connection() as conn:
        if runs.retrieve(conn, run_id) is None:
            raise Problem(404, "run_missing", "Run was not found.")
        items = signoffs.for_run(conn, run_id)
        repairers = conn.execute(
            "SELECT id, username FROM users WHERE id = ANY(%s)",
            ([item["repairer_id"] for item in items],),
        ).fetchall() if items else []
        name_map = {row["id"]: row["username"] for row in repairers}
        run = runs.retrieve(conn, run_id)
    return [{**item, "repairer": name_map.get(item["repairer_id"]),
             "dataset_id": run["dataset_id"]} for item in items]


def list_credentials(dataset_id, status, limit, offset):
    """Batch read-back of sign-off credentials, optionally scoped to one batch."""
    with pool.connection() as conn:
        if dataset_id is not None and datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        rows = signoffs.list_batch(conn, dataset_id, status, limit, offset)
    return rows
