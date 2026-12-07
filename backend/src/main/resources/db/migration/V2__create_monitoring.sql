CREATE TABLE measurement (
    id uuid PRIMARY KEY,
    machine_id uuid NOT NULL REFERENCES machine(id),
    measured_at timestamptz NOT NULL,
    temperature_c double precision NOT NULL CHECK (temperature_c BETWEEN -100 AND 1000),
    vibration_mm_s double precision NOT NULL CHECK (vibration_mm_s BETWEEN 0 AND 1000),
    current_a double precision NOT NULL CHECK (current_a BETWEEN 0 AND 10000),
    rotational_speed_rpm integer NOT NULL CHECK (rotational_speed_rpm BETWEEN 0 AND 1000000),
    UNIQUE (machine_id, measured_at)
);

CREATE TABLE alert (
    id uuid PRIMARY KEY,
    measurement_id uuid NOT NULL UNIQUE REFERENCES measurement(id),
    machine_id uuid NOT NULL REFERENCES machine(id),
    severity text NOT NULL CHECK (severity IN ('WARNING', 'CRITICAL')),
    message text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    acknowledged_at timestamptz,
    acknowledged_by text
);
CREATE INDEX alert_created_idx ON alert (created_at DESC, id DESC);

CREATE TABLE intervention (
    id uuid PRIMARY KEY,
    alert_id uuid NOT NULL UNIQUE REFERENCES alert(id),
    assignee_id uuid NOT NULL,
    description text NOT NULL,
    status text NOT NULL CHECK (status IN ('PLANNED', 'IN_PROGRESS', 'COMPLETED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX intervention_assignee_idx ON intervention (assignee_id, created_at DESC, id DESC);

CREATE TABLE intervention_report (
    id uuid PRIMARY KEY,
    intervention_id uuid NOT NULL REFERENCES intervention(id),
    author_id text NOT NULL,
    content text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX intervention_report_idx ON intervention_report (intervention_id, created_at, id);

CREATE TABLE prediction (
    id uuid PRIMARY KEY,
    measurement_id uuid NOT NULL REFERENCES measurement(id),
    machine_id uuid NOT NULL REFERENCES machine(id),
    kind text NOT NULL CHECK (kind IN ('FAILURE', 'ANOMALY', 'RUL')),
    model_version text NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX prediction_machine_idx ON prediction (machine_id, created_at DESC, id DESC);
