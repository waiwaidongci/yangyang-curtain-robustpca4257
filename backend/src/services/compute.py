import json
import logging

from src.database import pool
from src.domain import algorithm, decision
from src.domain.contract import Parameters
from src.models import audit, datasets, lineage, runs, signoffs


logger = logging.getLogger(__name__)


def _freeze_signed_segments(conn, run, records):
    """Signed segments keep their original single-run verification.

    Recomputation may move a segment above or below the re-check limit, but a
    segment the repair station already signed off keeps the original repeat
    channel and over-limit conclusion. Sign-offs created on a withdrawn
    predecessor are recovered through the replacement lineage. The new
    recomputed values remain visible alongside the frozen verification.
    """
    active = signoffs.active_for_chain(conn, run["id"])
    if not active:
        return [
            {**row, "signed_off": False,
             "original_signed_sparse_peak": None, "original_signed_review": None}
            for row in records
        ], set()
    # Latest sign-off wins if a segment was signed on more than one ancestor.
    frozen = {}
    for item in active:
        frozen[item["observation_id"]] = item["record_snapshot"]
    signed_ids = set(frozen)
    merged = []
    for row in records:
        snapshot = frozen.get(row["id"])
        if snapshot is None:
            merged.append({**row, "signed_off": False,
                           "original_signed_sparse_peak": None,
                           "original_signed_review": None})
            continue
        merged.append({
            **row,
            "signed_off": True,
            # Original verification remains authoritative for downstream work.
            "repeat_channel": snapshot["repeat_channel"],
            "review": snapshot["review"],
            "original_signed_sparse_peak": snapshot["sparse_peak"],
            "original_signed_review": snapshot["review"],
        })
    return merged, signed_ids


def process_one():
    with pool.connection() as conn:
        job = runs.claim(conn)
        if job is None:
            return False
        dataset = datasets.retrieve(conn, job["dataset_id"])
        # Returned readings are excluded from the replacement batch when it is
        # built; derive the exclusion list from the lineage of this run instead
        # of the swatch table, which stays anchored to the original batch.
        returned = set()
        for link in lineage.for_run(conn, job["id"]):
            swatches = conn.execute(
                "SELECT observation_id FROM loan_swatches WHERE id = ANY(%s)",
                (link["returned_swatch_ids"],),
            ).fetchall()
            returned.update(row["observation_id"] for row in swatches)
    rows = [row for row in dataset["rows"] if row["id"] not in returned]
    report = None
    failure = None
    try:
        parameters = Parameters.model_validate(job["parameters"])
        result = algorithm.evaluate(rows, parameters)
        records = result["records"]
        if not records or any(set(record) != set(records[0]) for record in records):
            raise ValueError("Calculation returned inconsistent output rows.")
        with pool.connection() as conn:
            records, signed_ids = _freeze_signed_segments(conn, job, records)
        report = {
            "dataset_sha256": dataset["checksum"],
            "observations": len(rows),
            "metrics": result["metrics"],
            "diagnostics": result["diagnostics"],
            "handoff": decision.handoff(result),
            "excluded_returned_swatches": sorted(returned),
            "signed_off_segments": sorted(signed_ids),
            "artifact": {"columns": list(records[0]), "records": records},
        }
        json.dumps(report, allow_nan=False)
    except ValueError as error:
        failure = str(error)[:300]
        report = None
    except Exception:
        logger.exception("Run %s failed", job["id"])
        failure = "Calculation failed. Review the runtime log and submit a new run."
        report = None
    with pool.connection() as conn:
        saved = runs.finish(conn, job["id"], job["claim_token"], report, failure)
        if saved:
            audit.record(conn, job["created_by"], "run.failed" if failure else "run.succeeded", job["id"],
                         {"attempt": job["attempts"], "replacement": bool(returned)})
    return True
