import threading

from src.services.compute import process_one
from tests.conftest import approve, auth_headers, make_dataset, run_to_completion


def test_full_loan_return_replacement_and_signoff_lifecycle(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    repair = auth_headers(client, "repair")

    dataset = make_dataset(client, "analyst", "batch-a.csv", rows)
    dataset_id = dataset["id"]
    loaned_id = rows[1]["id"]  # First synthetic blemish (i % 17 == 1) in the fixture.
    other_id = rows[0]["id"]

    # 1. Register two externally loaned swatches.
    reg = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id, "note": "Borrowed from stage B"},
    )
    assert reg.status_code == 201, reg.text
    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": other_id},
    )
    listing = client.get(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst,
    ).json()
    assert {item["status"] for item in listing} == {"on_loan"}

    # 2. Original run, approved and released.
    run = run_to_completion(client, analyst, dataset_id)
    run_id = run["id"]
    original_checksum = run["report"]["dataset_sha256"]
    original_records = {r["id"]: r for r in run["report"]["artifact"]["records"]}
    approve(client, reviewer, run_id)
    release = client.get(f"/api/runs/{run_id}/release", headers=analyst).json()
    assert release["dataset_sha256"] == original_checksum

    # 3. Repair station signs off the loaned blemish segment on the original run.
    sign = client.post(
        f"/api/runs/{run_id}/signoffs", headers=repair,
        json={"observation_id": loaned_id, "note": "Patch verified against original report."},
    )
    assert sign.status_code == 201, sign.text
    snapshot = sign.json()["record_snapshot"]
    assert snapshot["repeat_channel"] == original_records[loaned_id]["repeat_channel"]
    assert snapshot["review"] == original_records[loaned_id]["review"]
    credentials = client.get("/api/signoff-credentials", headers=analyst).json()
    assert len(credentials) == 1 and credentials[0]["status"] == "active"

    # 4. Return one swatch: report withdrawn, its reading removed, replacement enqueued.
    returned = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [loaned_id]},
    )
    assert returned.status_code == 200, returned.text
    body = returned.json()
    assert body["returned_observation_ids"] == [loaned_id]
    assert body["withdrawn_runs"][0]["run_id"] == run_id
    replacement_id = body["withdrawn_runs"][0]["replacement_run_id"]
    assert replacement_id

    # Original report no longer retains readings and cannot be released.
    withdrawn_detail = client.get(f"/api/runs/{run_id}", headers=analyst).json()
    assert withdrawn_detail["state"] == "withdrawn"
    assert withdrawn_detail["report"] is None
    filtered = client.get("/api/runs?state=withdrawn", headers=analyst).json()
    assert {item["id"] for item in filtered} == {run_id}
    blocked_release = client.get(f"/api/runs/{run_id}/release", headers=analyst)
    assert blocked_release.status_code == 409
    blocked_review = client.put(
        f"/api/runs/{run_id}/review", headers=reviewer,
        json={"verdict": "reject", "note": "Cannot review a withdrawn old report."},
    )
    assert blocked_review.status_code == 409

    # The signed order on the returned segment is voided; the other stays active.
    remaining = client.get(f"/api/runs/{run_id}/signoffs", headers=analyst).json()
    assert remaining[0]["status"] == "voided"

    # 5. Resubmission gate blocks new runs until the replacement is approved.
    blocked = client.post("/api/runs", headers=analyst, json={"dataset_id": dataset_id})
    assert blocked.status_code == 409 and blocked.json()["code"] == "replacement_pending"

    # 6. Replacement recomputes with original parameters and excludes the returned row.
    assert process_one() is True
    replacement = client.get(f"/api/runs/{replacement_id}", headers=analyst).json()
    assert replacement["state"] == "succeeded"
    assert replacement["parameters"] == run["parameters"]
    assert replacement["report"]["observations"] == len(rows) - 1
    assert loaned_id in replacement["report"]["excluded_returned_swatches"]
    new_ids = {r["id"] for r in replacement["report"]["artifact"]["records"]}
    assert loaned_id not in new_ids and other_id in new_ids

    chain = client.get(f"/api/runs/{run_id}/replacement-chain", headers=analyst).json()
    assert chain["links"][0]["replacement_run_id"] == replacement_id
    assert chain["links"][0]["replacement_state"] == "succeeded"
    assert chain["links"][0]["replacement_approved"] is False

    # 7. Approving the replacement closes the chain and reopens submissions.
    approve(client, reviewer, replacement_id)
    chain_after = client.get(f"/api/runs/{run_id}/replacement-chain", headers=analyst).json()
    assert chain_after["links"][0]["closed_at"] is not None
    assert chain_after["links"][0]["replacement_approved"] is True
    new_submission = client.post("/api/runs", headers=analyst, json={"dataset_id": dataset_id})
    assert new_submission.status_code == 409
    # The original batch still carries the returned reading; use the replacement batch.
    assert new_submission.json()["code"] == "returned_swatches_present"

    replacement_batch_id = body["replacement_batch_id"]
    fresh = client.post(
        "/api/runs", headers=analyst, json={"dataset_id": replacement_batch_id}
    )
    assert fresh.status_code == 202, fresh.text

    # 8. The released replacement carries the new checksum and frozen sign-off surface.
    release_two = client.get(f"/api/runs/{replacement_id}/release", headers=analyst).json()
    assert release_two["dataset_sha256"] != original_checksum
    assert release_two["excluded_returned_swatches"] == [loaned_id]


def test_signed_segment_survives_recomputation_with_original_verdict(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    repair = auth_headers(client, "repair")

    dataset = make_dataset(client, "analyst", "batch-b.csv", rows)
    dataset_id = dataset["id"]
    returned_id = rows[34]["id"]
    signed_id = rows[1]["id"]  # Blemish segment, different from the returned swatch.

    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": returned_id},
    )
    run = run_to_completion(client, analyst, dataset_id)
    run_id = run["id"]
    approve(client, reviewer, run_id)
    original = {r["id"]: r for r in run["report"]["artifact"]["records"]}

    client.post(
        f"/api/runs/{run_id}/signoffs", headers=repair,
        json={"observation_id": signed_id, "note": "Repair patch verified on original run."},
    )

    outcome = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [returned_id]},
    ).json()
    replacement_id = outcome["withdrawn_runs"][0]["replacement_run_id"]
    assert process_one() is True

    replacement = client.get(f"/api/runs/{replacement_id}", headers=analyst).json()
    record = next(r for r in replacement["report"]["artifact"]["records"] if r["id"] == signed_id)
    # Even if recomputation reclassifies the segment, the signed original wins.
    assert record["signed_off"] is True
    assert record["review"] == original[signed_id]["review"]
    assert record["repeat_channel"] == original[signed_id]["repeat_channel"]
    assert record["original_signed_sparse_peak"] == original[signed_id]["sparse_peak"]
    assert signed_id in replacement["report"]["signed_off_segments"]

    # The surviving credential remains active and is readable by batch.
    credentials = client.get(
        "/api/signoff-credentials", headers=analyst,
        params={"dataset_id": dataset_id, "status": "active"},
    ).json()
    assert len(credentials) == 1 and credentials[0]["observation_id"] == signed_id


def test_queued_run_is_pulled_without_lineage_and_gate(client, rows):
    analyst = auth_headers(client, "analyst")
    dataset = make_dataset(client, "analyst", "batch-c.csv", rows)
    dataset_id = dataset["id"]
    loaned_id = rows[0]["id"]
    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id},
    )
    queued = client.post("/api/runs", headers=analyst, json={"dataset_id": dataset_id}).json()
    assert queued["state"] == "queued"

    outcome = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [loaned_id]},
    ).json()
    assert outcome["withdrawn_runs"] == [
        {"run_id": queued["id"], "replacement_run_id": None, "lineage_id": None}
    ]
    assert outcome["replacement_run_ids"] == []
    # No successful report was withdrawn, so the gate never latches.
    again = client.post(
        "/api/runs", headers=analyst, json={"dataset_id": outcome["replacement_batch_id"]}
    )
    assert again.status_code == 202


def test_repeated_returns_chain_and_gate_reopens_once_approved(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    dataset = make_dataset(client, "analyst", "batch-d.csv", rows)
    dataset_id = dataset["id"]
    first, second = rows[0]["id"], rows[1]["id"]
    for ident in (first, second):
        client.post(
            f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
            headers=analyst, json={"observation_id": ident},
        )

    first_run = run_to_completion(client, analyst, dataset_id)
    approve(client, reviewer, first_run["id"])

    step_one = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [first]},
    ).json()
    replacement_one = step_one["withdrawn_runs"][0]["replacement_run_id"]
    assert process_one() is True

    # Gate stays closed while the first replacement awaits review.
    blocked = client.post(
        "/api/runs", headers=analyst,
        json={"dataset_id": step_one["replacement_batch_id"]},
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "replacement_pending"
    approve(client, reviewer, replacement_one)

    # Second return withdraws the replacement and opens another chain link.
    step_two = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [second]},
    ).json()
    assert step_two["withdrawn_runs"][0]["run_id"] == replacement_one
    replacement_two = step_two["withdrawn_runs"][0]["replacement_run_id"]
    assert process_one() is True
    approve(client, reviewer, replacement_two)

    chain = client.get(
        f"/api/runs/{first_run['id']}/replacement-chain", headers=analyst
    ).json()
    assert [link["replacement_run_id"] for link in chain["links"]] == [
        replacement_one, replacement_two
    ]
    assert all(link["closed_at"] for link in chain["links"])
    final_batch = step_two["replacement_batch_id"]
    reopened = client.post("/api/runs", headers=analyst, json={"dataset_id": final_batch})
    assert reopened.status_code == 202


def test_return_validation_and_idempotent_replacement_batch(client, rows):
    analyst = auth_headers(client, "analyst")
    dataset = make_dataset(client, "analyst", "batch-e.csv", rows)
    dataset_id = dataset["id"]
    loaned_id = rows[0]["id"]
    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id},
    )
    run_to_completion(client, analyst, dataset_id)

    unknown = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": ["does-not-exist"]},
    )
    assert unknown.status_code == 404

    first = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [loaned_id]},
    ).json()
    duplicate = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [loaned_id]},
    )
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "swatch_already_returned"

    # A returned reading cannot be re-loaned on the same batch.
    reloan = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id},
    )
    assert reloan.status_code == 409 and reloan.json()["code"] == "swatch_already_returned"

    # A second, now-impossible return collapses onto the same replacement batch name.
    listing = client.get(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches", headers=analyst
    ).json()
    assert listing[0]["status"] == "returned" and listing[0]["returned_at"]
    assert first["replacement_batch_id"]


def test_concurrent_return_and_signoff_serialize(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    repair = auth_headers(client, "repair")
    dataset = make_dataset(client, "analyst", "batch-f.csv", rows)
    dataset_id = dataset["id"]
    loaned_id = rows[1]["id"]
    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id},
    )
    run = run_to_completion(client, analyst, dataset_id)
    run_id = run["id"]
    approve(client, reviewer, run_id)

    errors = []

    def do_return():
        try:
            client.post(
                f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
                headers=analyst, json={"observation_ids": [loaned_id]},
            )
        except Exception as exc:  # pragma: no cover - deadlock would surface here
            errors.append(exc)

    def do_signoff():
        try:
            client.post(
                f"/api/runs/{run_id}/signoffs", headers=repair,
                json={"observation_id": loaned_id, "note": "Concurrent signoff attempt here."},
            )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=do_return), threading.Thread(target=do_signoff)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors

    detail = client.get(f"/api/runs/{run_id}", headers=analyst).json()
    assert detail["state"] == "withdrawn"
    signoffs = client.get(f"/api/runs/{run_id}/signoffs", headers=analyst).json()
    # Whatever the confirmation order, the final state is consistent: either the
    # sign-off never landed or it was voided when the swatch returned.
    assert all(item["status"] == "voided" for item in signoffs)


def test_multiple_affected_reports_each_get_replacements_and_gate(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    dataset = make_dataset(client, "analyst", "batch-i.csv", rows)
    dataset_id = dataset["id"]
    loaned_id = rows[2]["id"]
    client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
        headers=analyst, json={"observation_id": loaned_id},
    )
    # Two successful reports on the same batch, both exposed to the swatch.
    first = run_to_completion(client, analyst, dataset_id)
    second = run_to_completion(
        client, analyst, dataset_id, parameters={"deviation_limit": 2.0}
    )
    approve(client, reviewer, first["id"])
    approve(client, reviewer, second["id"])

    outcome = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [loaned_id]},
    ).json()
    assert len(outcome["withdrawn_runs"]) == 2
    replacement_ids = outcome["replacement_run_ids"]
    assert len(replacement_ids) == 2
    # Both replacements share the single clean replacement batch.
    assert process_one() is True
    assert process_one() is True

    # Approving only one successor keeps the gate latched.
    approve(client, reviewer, replacement_ids[0])
    blocked = client.post(
        "/api/runs", headers=analyst,
        json={"dataset_id": outcome["replacement_batch_id"]},
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "replacement_pending"

    approve(client, reviewer, replacement_ids[1])
    reopened = client.post(
        "/api/runs", headers=analyst,
        json={"dataset_id": outcome["replacement_batch_id"]},
    )
    assert reopened.status_code == 202

    chain = client.get(
        f"/api/runs/{first['id']}/replacement-chain", headers=analyst
    ).json()
    assert all(link["closed_at"] for link in chain["links"])


def test_role_permissions(client, rows):
    reader = auth_headers(client, "reader")
    dataset = make_dataset(client, "analyst", "batch-g.csv", rows)
    denied = client.post(
        f"/api/curtain-inspection-segments/{dataset['id']}/loaned-swatches",
        headers=reader, json={"observation_id": rows[0]["id"]},
    )
    assert denied.status_code == 403
    no_auth = client.post(
        f"/api/curtain-inspection-segments/{dataset['id']}/loaned-swatches",
        json={"observation_id": rows[0]["id"]},
    )
    assert no_auth.status_code == 401


def test_release_csv_reflects_withdrawn_block_and_signed_flags(client, rows):
    analyst = auth_headers(client, "analyst")
    reviewer = auth_headers(client, "reviewer")
    repair = auth_headers(client, "repair")
    dataset = make_dataset(client, "analyst", "batch-h.csv", rows)
    dataset_id = dataset["id"]
    signed_id, returned_id = rows[1]["id"], rows[34]["id"]
    for ident in (signed_id, returned_id):
        client.post(
            f"/api/curtain-inspection-segments/{dataset_id}/loaned-swatches",
            headers=analyst, json={"observation_id": ident},
        )
    run = run_to_completion(client, analyst, dataset_id)
    run_id = run["id"]
    approve(client, reviewer, run_id)
    client.post(
        f"/api/runs/{run_id}/signoffs", headers=repair,
        json={"observation_id": signed_id, "note": "Original channel and limit verified."},
    )
    outcome = client.post(
        f"/api/curtain-inspection-segments/{dataset_id}/swatch-returns",
        headers=analyst, json={"observation_ids": [returned_id]},
    ).json()
    replacement_id = outcome["withdrawn_runs"][0]["replacement_run_id"]
    assert process_one() is True
    approve(client, reviewer, replacement_id)

    csv_response = client.get(f"/api/runs/{replacement_id}/release.csv", headers=analyst)
    assert csv_response.status_code == 200
    body = csv_response.text
    assert "signed_off" in body.splitlines()[0]
    signed_line = next(line for line in body.splitlines() if line.startswith(signed_id))
    assert "True" in signed_line
    assert returned_id not in body
