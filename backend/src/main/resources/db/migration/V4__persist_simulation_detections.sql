ALTER TABLE prediction ADD COLUMN simulation_run_id uuid;
ALTER TABLE prediction ADD COLUMN simulation_step bigint;
ALTER TABLE prediction DROP CONSTRAINT prediction_input_source_check;
ALTER TABLE prediction ADD CONSTRAINT prediction_input_source_check CHECK (
    (simulation_run_id IS NULL AND simulation_step IS NULL AND (
        (measurement_id IS NOT NULL AND ai4i_input IS NULL)
        OR (measurement_id IS NULL AND kind = 'FAILURE' AND ai4i_input IS NOT NULL)
    ))
    OR (simulation_run_id IS NOT NULL AND simulation_step IS NOT NULL AND simulation_step >= 0
        AND measurement_id IS NULL AND kind = 'FAILURE')
);
CREATE UNIQUE INDEX prediction_simulation_step_idx
    ON prediction (machine_id, simulation_run_id, simulation_step)
    WHERE simulation_run_id IS NOT NULL;

ALTER TABLE alert ALTER COLUMN measurement_id DROP NOT NULL;
ALTER TABLE alert ADD COLUMN prediction_id uuid UNIQUE REFERENCES prediction(id);
ALTER TABLE alert ADD COLUMN detection_types jsonb;
ALTER TABLE alert ADD CONSTRAINT alert_source_check CHECK (
    (measurement_id IS NOT NULL AND prediction_id IS NULL AND detection_types IS NULL)
    OR (measurement_id IS NULL AND prediction_id IS NOT NULL AND detection_types IS NOT NULL)
);
ALTER TABLE prediction ADD COLUMN simulation_alert_id uuid REFERENCES alert(id);
