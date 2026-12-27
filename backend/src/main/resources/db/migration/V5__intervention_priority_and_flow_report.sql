ALTER TABLE intervention
    ADD COLUMN priority text NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')),
    ADD COLUMN assignee_name text;

ALTER TABLE intervention_report
    ADD COLUMN flow_before_l_min numeric(11, 3) CHECK (flow_before_l_min >= 0),
    ADD COLUMN flow_after_l_min numeric(11, 3) CHECK (flow_after_l_min >= 0),
    ADD CONSTRAINT intervention_report_flow_pair_check
        CHECK ((flow_before_l_min IS NULL) = (flow_after_l_min IS NULL));
