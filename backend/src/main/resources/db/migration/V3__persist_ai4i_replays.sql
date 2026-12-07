ALTER TABLE prediction ALTER COLUMN measurement_id DROP NOT NULL;
ALTER TABLE prediction ADD COLUMN ai4i_input jsonb;

ALTER TABLE prediction ADD CONSTRAINT prediction_input_source_check CHECK (
    (measurement_id IS NOT NULL AND ai4i_input IS NULL)
    OR (measurement_id IS NULL AND kind = 'FAILURE' AND ai4i_input IS NOT NULL)
);
