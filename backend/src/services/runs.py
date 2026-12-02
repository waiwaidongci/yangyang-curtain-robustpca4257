from src.cache import wake_worker
from src.database import pool
from src.enums import RunState
from src.errors import Problem
from src.models import audit, datasets, loan_swatches, runs
from src.services.loans import ensure_gate_closed


def submit(data, actor_id, key):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        ensure_gate_closed(conn)
        # Readings of returned swatches must never enter a new calculation.
        returned = {row["observation_id"] for row in loan_swatches.returned_existing(conn, data.dataset_id)}
        if returned:
            raise Problem(
                409, "returned_swatches_present",
                "This batch still contains returned loaned swatches. Submit against the replacement batch.",
            )
        run, created = runs.enqueue(conn, data, actor_id, key)
        if run["dataset_id"] != data.dataset_id or run["parameters"] != data.parameters.model_dump():
            raise Problem(409, "request_key_conflict", "Use a different idempotency key for this run.")
        if created:
            audit.record(conn, actor_id, "run.queued", run["id"], {"dataset_id": str(data.dataset_id)})
    if created:
        wake_worker()
    return run


def detail(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    if run["state"] == RunState.WITHDRAWN:
        # Original readings are no longer retained; the summary points at the chain.
        run = {**run, "report": None,
               "withdrawal_reason": "Loaned swatches were returned and this report was withdrawn."}
    return run


def list_runs(state, limit, offset):
    with pool.connection() as conn:
        return runs.latest(conn, state.value if state else None, limit, offset)
