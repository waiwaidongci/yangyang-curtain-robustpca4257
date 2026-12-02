"""Lifecycle of loaned swatches and the replacement reports they trigger."""
import hashlib
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from src.cache import wake_worker
from src.database import pool
from src.enums import RunState, SwatchStatus
from src.errors import Problem
from src.models import audit, datasets, lineage, loan_swatches, reviews, runs, signoffs
from src.domain.contract import Parameters


REPLACEMENT_SUFFIX = "-returned"


def _observation_index(dataset):
    return {row["id"]: row for row in dataset["rows"]}


def register_swatch(dataset_id, data, actor_id):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        if data.observation_id not in _observation_index(dataset):
            raise Problem(404, "observation_missing",
                          "That observation id is not part of this batch.")
        swatch = loan_swatches.register(conn, dataset_id, data.observation_id, actor_id, data.note)
        if swatch is None:
            raise Problem(409, "swatch_already_returned",
                          "A returned swatch cannot be re-loaned in this batch.")
        audit.record(conn, actor_id, "swatch.registered", swatch["id"],
                     {"dataset_id": str(dataset_id), "observation_id": data.observation_id})
    return swatch


def list_swatches(dataset_id, status):
    with pool.connection() as conn:
        if datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        return loan_swatches.for_dataset(conn, dataset_id, status)


def _replacement_name(conn, base_name):
    """Each return round gets a fresh, ordered replacement batch name."""
    pattern = f"{base_name}{REPLACEMENT_SUFFIX}-%"
    existing = {
        row["name"] for row in conn.execute(
            "SELECT name FROM datasets WHERE name LIKE %s", (pattern,)
        ).fetchall()
    }
    index = len(existing) + 1
    # Guard against prefix collisions between independently named base batches.
    while f"{base_name}{REPLACEMENT_SUFFIX}-{index}" in existing:
        index += 1
    return f"{base_name}{REPLACEMENT_SUFFIX}-{index}"


def _replacement_dataset(conn, base_name, kept_rows, actor_id):
    """Remaining observations keep the original parameters; only returned rows leave."""
    if len(kept_rows) < 35:
        raise Problem(409, "replacement_too_small",
                      "Returning these swatches would leave fewer than the minimum observations.")
    candidate = _replacement_name(conn, base_name)
    item, _ = datasets.insert(conn, candidate, _checksum(kept_rows), kept_rows, actor_id)
    return conn.execute("SELECT * FROM datasets WHERE id=%s", (item["id"],)).fetchone()


def _current_batch(conn, dataset):
    """Newest replacement batch for this base name, else the original batch."""
    rows = conn.execute(
        "SELECT * FROM datasets WHERE name=%s OR name LIKE %s ORDER BY created_at DESC, id DESC",
        (dataset["name"], f"{dataset['name']}{REPLACEMENT_SUFFIX}%"),
    ).fetchall()
    return rows[0] if rows else dataset


def _lineage_dataset_ids(conn, dataset_id):
    """The original batch and every replacement batch sharing its base name."""
    base = datasets.retrieve(conn, dataset_id)
    if base is None:
        return [dataset_id]
    rows = conn.execute(
        "SELECT id FROM datasets WHERE name=%s OR name LIKE %s",
        (base["name"], f"{base['name']}{REPLACEMENT_SUFFIX}%"),
    ).fetchall()
    return [row["id"] for row in rows]


def _checksum(rows):
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def return_swatches(dataset_id, data, actor_id):
    """Confirm returns in one transaction; withdrawals and replacements share that order."""
    requested = list(dict.fromkeys(data.observation_ids))
    replacements_enqueued = []
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        known = _observation_index(dataset)
        unknown = [ident for ident in requested if ident not in known]
        if unknown:
            raise Problem(404, "observation_missing",
                          f"Unknown observation ids in this batch: {', '.join(unknown[:5])}.")
        # Lock every affected swatch in a fixed order so concurrent returns and
        # sign-off confirmations serialize by swatch instead of deadlocking.
        locked = loan_swatches.by_observations(conn, dataset_id, requested, lock=True)
        locked_map = {row["observation_id"]: row for row in locked}
        missing_registration = [ident for ident in requested if ident not in locked_map]
        if missing_registration:
            raise Problem(409, "swatch_not_loaned",
                          "Only registered loaned swatches can be returned.")
        already = [ident for ident, row in locked_map.items() if row["status"] == SwatchStatus.RETURNED]
        if already:
            raise Problem(409, "swatch_already_returned",
                          f"Already returned: {', '.join(sorted(already)[:5])}.")

        returned_swatch_ids = []
        for ident in requested:
            row = loan_swatches.mark_returned(conn, locked_map[ident]["id"], actor_id)
            returned_swatch_ids.append(row["id"])
        returned_ids = set(requested)

        # Returns can hit reports already living on an earlier replacement batch.
        related_dataset_ids = _lineage_dataset_ids(conn, dataset_id)
        affected = runs.affected_by_return(conn, related_dataset_ids)
        withdrawn = []
        replacement_batch = None
        if affected:
            # Build the next clean batch from the newest surviving batch so
            # multi-round returns keep shrinking the same replacement lineage.
            current = _current_batch(conn, dataset)
            kept_rows = [row for row in current["rows"] if row["id"] not in returned_ids]
            replacement_batch = _replacement_dataset(
                conn, dataset["name"], kept_rows, actor_id
            )
        for run in affected:
            if run["state"] == RunState.QUEUED:
                # A queued job is not yet a report: pull it, no lineage or order.
                runs.withdraw(conn, run["id"])
                withdrawn.append({"run_id": run["id"], "replacement_run_id": None,
                                  "lineage_id": None})
                audit.record(conn, actor_id, "run.withdrawn", run["id"],
                             {"queued": True, "returned": sorted(returned_ids)})
                continue
            # Only the signed orders whose own reading left are invalidated.
            # Other signed segments stay active and travel through the chain.
            signoffs.void_returned_segments(conn, run["id"], list(returned_ids))
            runs.withdraw(conn, run["id"])
            link = lineage.open_lineage(conn, run["id"], run["dataset_id"], returned_swatch_ids)
            replacement = _enqueue_replacement(conn, run, replacement_batch, actor_id)
            lineage.attach_replacement(conn, link["id"], replacement["id"])
            replacements_enqueued.append(replacement["id"])
            withdrawn.append({"run_id": run["id"], "replacement_run_id": replacement["id"],
                              "lineage_id": link["id"]})
            audit.record(conn, actor_id, "run.withdrawn", run["id"],
                         {"replacement_run_id": str(replacement["id"]),
                          "returned": sorted(returned_ids)})

        audit.record(conn, actor_id, "swatch.returned", dataset_id,
                     {"observation_ids": sorted(returned_ids),
                      "withdrawn_runs": len(withdrawn)})
        result = {
            "dataset_id": dataset_id,
            "returned_observation_ids": sorted(returned_ids),
            "withdrawn_runs": withdrawn,
            "replacement_batch_id": replacement_batch["id"] if replacement_batch else None,
            "replacement_run_ids": replacements_enqueued,
        }
    for _ in replacements_enqueued:
        wake_worker()
    return result


def _enqueue_replacement(conn, original, replacement_dataset, actor_id):
    parameters = Parameters.model_validate(original["parameters"])
    payload = parameters.model_dump()
    return conn.execute(
        """INSERT INTO runs(id,dataset_id,parameters,created_by)
        VALUES (%s,%s,%s,%s) RETURNING
        id, dataset_id, parameters, state, attempts, created_at, finished_at, failure""",
        (uuid4(), replacement_dataset["id"], Jsonb(payload), original["created_by"]),
    ).fetchone()


def ensure_gate_closed(conn):
    """No new orders while a returned swatch's chain awaits an approved successor."""
    if loan_swatches.has_pending_chain(conn):
        raise Problem(409, "replacement_pending",
                      "New runs are blocked until every report using returned swatches "
                      "has an approved replacement.")


def replacement_chain(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        links = lineage.batch_chain(conn, run_id)
        if not links:
            # Also support reading from a replacement run back to its origin.
            links = lineage.for_run(conn, run_id)
        enriched = []
        for link in links:
            state = approved = None
            if link["replacement_run_id"] is not None:
                successor = runs.retrieve(conn, link["replacement_run_id"])
                if successor is not None:
                    state = successor["state"]
                    approved = (reviews.retrieve(conn, successor["id"]) or {}).get("verdict") == "approve"
            enriched.append({**link, "replacement_state": state,
                             "replacement_approved": approved})
        return {"root_run_id": run_id, "links": enriched}
