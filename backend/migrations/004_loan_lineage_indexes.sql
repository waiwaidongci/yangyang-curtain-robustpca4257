CREATE INDEX loan_swatches_dataset ON loan_swatches (dataset_id, observation_id);
CREATE INDEX loan_swatches_status ON loan_swatches (status, dataset_id);
CREATE INDEX run_lineage_open ON run_lineage (withdrawn_run_id) WHERE closed_at IS NULL;
CREATE INDEX run_lineage_replacement ON run_lineage (replacement_run_id);
CREATE INDEX signoffs_run ON signoffs (run_id, observation_id);
CREATE INDEX signoffs_status ON signoffs (status, created_at DESC);
