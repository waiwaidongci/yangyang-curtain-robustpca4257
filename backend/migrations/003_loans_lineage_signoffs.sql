-- Loaned inspection swatches, run replacement lineage and repair-station sign-offs.
-- A swatch is an observation row borrowed from another batch. Once it is returned
-- its reading is removed from every batch that used it and the affected reports are
-- withdrawn in the same transaction.
ALTER TABLE runs DROP CONSTRAINT runs_state_check;
ALTER TABLE runs ADD CONSTRAINT runs_state_check CHECK (
    state IN ('queued','running','succeeded','failed','withdrawn')
);
-- A withdrawn report keeps no original readings: its report payload is cleared,
-- so the succeeded/report implication must become a one-way implication.
ALTER TABLE runs DROP CONSTRAINT runs_check1;
ALTER TABLE runs ADD CONSTRAINT runs_succeeded_check CHECK (
    (state='succeeded') = (report IS NOT NULL)
);
-- Withdrawn runs are terminal too, and must carry a finished timestamp.
ALTER TABLE runs DROP CONSTRAINT runs_check3;
ALTER TABLE runs ADD CONSTRAINT runs_terminal_check CHECK (
    (state IN ('succeeded','failed','withdrawn')) = (finished_at IS NOT NULL)
);

-- The repair station owns segment sign-offs and reads back its credentials.
ALTER TABLE users DROP CONSTRAINT users_role_check;
ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (
    role IN ('analyst','reviewer','reader','repair')
);

CREATE TABLE loan_swatches (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    observation_id text NOT NULL,
    status text NOT NULL DEFAULT 'on_loan' CHECK (status IN ('on_loan','returned')),
    registered_by uuid NOT NULL REFERENCES users(id),
    returned_by uuid REFERENCES users(id),
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    returned_at timestamptz,
    UNIQUE (dataset_id, observation_id),
    CHECK ((status='returned') = (returned_at IS NOT NULL AND returned_by IS NOT NULL))
);

-- Each withdrawal fans out into replacement runs. A row stays open until the
-- replacement run has been approved; it closes the resubmission gate.
CREATE TABLE run_lineage (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    withdrawn_run_id uuid NOT NULL REFERENCES runs(id),
    replacement_run_id uuid REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    returned_swatch_ids uuid[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz
);

CREATE TABLE signoffs (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    observation_id text NOT NULL,
    repairer_id uuid NOT NULL REFERENCES users(id),
    note text NOT NULL CHECK (char_length(note) BETWEEN 8 AND 600),
    -- Snapshot of the original run's verdict for this segment. Recomputed
    -- replacement reports never overwrite an already signed-off segment.
    record_snapshot jsonb NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','voided')),
    created_at timestamptz NOT NULL DEFAULT now(),
    voided_at timestamptz,
    UNIQUE (run_id, observation_id),
    CHECK ((status='voided') = (voided_at IS NOT NULL))
);
