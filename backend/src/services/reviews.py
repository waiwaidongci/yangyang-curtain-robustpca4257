from src.database import pool
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, lineage, reviews, runs


def read(run_id):
    with pool.connection() as conn:
        review = reviews.retrieve(conn, run_id)
    if review is None:
        raise Problem(404, "review_missing", "The run has no final review.")
    return review


def decide(run_id, actor_id, data):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id, lock=True)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if run["state"] == RunState.WITHDRAWN:
            raise Problem(409, "run_withdrawn",
                          "Withdrawn reports cannot be reviewed. Follow its replacement chain.")
        existing = reviews.retrieve(conn, run_id)
        if existing is not None:
            if existing["verdict"] == data.verdict and existing["note"] == data.note:
                return existing
            raise Problem(409, "review_finalized", "This run already has a final review.")
        if run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "run_not_complete", "Review requires a successful run.")
        if data.verdict == Verdict.APPROVE and not run["report"]["handoff"]["eligible"]:
            raise Problem(409, "gate_not_met", "The reported value did not meet the handoff rule.")
        review = reviews.create(conn, run_id, actor_id, data)
        if data.verdict == Verdict.APPROVE:
            # An approved successor closes every open chain link it satisfies,
            # which lifts the resubmission gate for the returned swatches.
            open_links = lineage.open_for_replacement(conn, run_id)
            lineage.close(conn, [link["id"] for link in open_links])
            audit.record(conn, actor_id, "lineage.closed", run_id,
                         {"links": len(open_links)})
        audit.record(conn, actor_id, "review.finalized", run_id, {"verdict": data.verdict.value})
        return review
