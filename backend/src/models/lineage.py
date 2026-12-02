def open_lineage(conn, withdrawn_run_id, dataset_id, swatch_ids):
    return conn.execute(
        """INSERT INTO run_lineage(withdrawn_run_id,dataset_id,returned_swatch_ids)
        VALUES (%s,%s,%s) RETURNING id, withdrawn_run_id, replacement_run_id,
        returned_swatch_ids, created_at, closed_at""",
        (withdrawn_run_id, dataset_id, swatch_ids),
    ).fetchone()


def attach_replacement(conn, lineage_id, replacement_run_id):
    return conn.execute(
        "UPDATE run_lineage SET replacement_run_id=%s WHERE id=%s RETURNING id",
        (replacement_run_id, lineage_id),
    ).fetchone()


def for_run(conn, run_id):
    return conn.execute(
        """SELECT l.id, l.withdrawn_run_id, l.replacement_run_id, l.dataset_id,
        l.returned_swatch_ids, l.created_at, l.closed_at
        FROM run_lineage l WHERE l.withdrawn_run_id=%s OR l.replacement_run_id=%s
        ORDER BY l.id""",
        (run_id, run_id),
    ).fetchall()


def open_for_replacement(conn, replacement_run_id):
    return conn.execute(
        "SELECT * FROM run_lineage WHERE replacement_run_id=%s AND closed_at IS NULL",
        (replacement_run_id,),
    ).fetchall()


def close(conn, lineage_ids):
    if not lineage_ids:
        return
    conn.execute(
        "UPDATE run_lineage SET closed_at=now() WHERE id = ANY(%s) AND closed_at IS NULL",
        (lineage_ids,),
    )


def batch_chain(conn, run_id):
    """Walk the replacement chain rooted at a withdrawn run, newest link first."""
    return conn.execute(
        """WITH RECURSIVE chain AS (
            SELECT l.id, l.withdrawn_run_id, l.replacement_run_id, l.dataset_id,
                   l.returned_swatch_ids, l.created_at, l.closed_at, 0 AS depth
            FROM run_lineage l WHERE l.withdrawn_run_id=%s
            UNION ALL
            SELECT next.id, next.withdrawn_run_id, next.replacement_run_id,
                   next.dataset_id, next.returned_swatch_ids, next.created_at,
                   next.closed_at, chain.depth + 1
            FROM run_lineage next JOIN chain ON next.withdrawn_run_id=chain.replacement_run_id
        ) SELECT * FROM chain ORDER BY depth""",
        (run_id,),
    ).fetchall()
