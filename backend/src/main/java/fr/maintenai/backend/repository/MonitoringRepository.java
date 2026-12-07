package fr.maintenai.backend.repository;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import java.sql.Types;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

@Repository
public class MonitoringRepository {
    private final JdbcClient sql;

    public MonitoringRepository(JdbcClient sql) {
        this.sql = sql;
    }

    public DashboardCounts dashboardCounts() {
        return sql.sql("""
                SELECT count(*) AS machines,
                    count(*) FILTER (WHERE status = 'ACTIVE') AS active_machines,
                    count(*) FILTER (WHERE status = 'UNAVAILABLE') AS unavailable_machines,
                    count(*) FILTER (WHERE status = 'MAINTENANCE') AS maintenance_machines,
                    count(*) FILTER (WHERE status = 'DISABLED') AS disabled_machines,
                    (SELECT count(*) FROM measurement WHERE measured_at >= now() - interval '24 hours')
                        AS recent_measurements,
                    (SELECT count(*) FROM alert WHERE acknowledged_at IS NULL) AS open_alerts,
                    (SELECT count(*) FROM alert WHERE acknowledged_at IS NULL AND severity = 'CRITICAL')
                        AS open_critical_alerts
                FROM machine
                """).query(DashboardCounts.class).single();
    }

    public List<Alert> recentAlerts(int limit) {
        return sql.sql("SELECT * FROM alert ORDER BY created_at DESC, id DESC LIMIT :limit")
                .param("limit", limit).query(Alert.class).list();
    }

    public List<ModelUsage> modelUsage() {
        return sql.sql("""
                SELECT kind, model_version, count(*) AS prediction_count, max(created_at) AS last_prediction_at
                FROM prediction GROUP BY kind, model_version
                ORDER BY last_prediction_at DESC, kind, model_version
                """).query(ModelUsage.class).list();
    }

    public Optional<Measurement> insertMeasurement(MeasurementInput input) {
        return sql.sql("""
                INSERT INTO measurement VALUES (:id, :machine, :time, :temperature, :vibration, :current, :speed)
                ON CONFLICT (machine_id, measured_at) DO NOTHING RETURNING *
                """).param("id", UUID.randomUUID()).param("machine", input.machineId())
                .param("time", input.measuredAt()).param("temperature", input.temperatureC())
                .param("vibration", input.vibrationMmS()).param("current", input.currentA())
                .param("speed", input.rotationalSpeedRpm()).query(Measurement.class).optional();
    }

    public List<Measurement> measurements(UUID machineId, int limit) {
        return sql.sql("SELECT * FROM measurement WHERE machine_id=:machine ORDER BY measured_at DESC LIMIT :limit")
                .param("machine", machineId).param("limit", limit).query(Measurement.class).list();
    }

    public void insertAlert(Measurement measurement, String severity, String message) {
        sql.sql("""
                INSERT INTO alert (id, measurement_id, machine_id, severity, message)
                VALUES (:id, :measurement, :machine, :severity, :message)
                """).param("id", UUID.randomUUID()).param("measurement", measurement.id())
                .param("machine", measurement.machineId()).param("severity", severity).param("message", message).update();
    }

    public List<Alert> alerts() {
        return recentAlerts(100);
    }

    public Optional<Alert> alert(UUID id) {
        return sql.sql("SELECT * FROM alert WHERE id=:id").param("id", id).query(Alert.class).optional();
    }

    public Optional<Alert> acknowledge(UUID id, String subject) {
        return sql.sql("""
                UPDATE alert SET acknowledged_at=coalesce(acknowledged_at, now()),
                    acknowledged_by=coalesce(acknowledged_by, :subject) WHERE id=:id RETURNING *
                """).param("id", id).param("subject", subject).query(Alert.class).optional();
    }

    public Optional<Intervention> insertIntervention(InterventionInput input) {
        return sql.sql("""
                INSERT INTO intervention (id, alert_id, assignee_id, description, status)
                VALUES (:id, :alert, :assignee, :description, 'PLANNED')
                ON CONFLICT (alert_id) DO NOTHING RETURNING *
                """).param("id", UUID.randomUUID()).param("alert", input.alertId())
                .param("assignee", input.assigneeId()).param("description", input.description().strip())
                .query(Intervention.class).optional();
    }

    public List<Intervention> interventions(UUID assignee) {
        var where = assignee == null ? "" : "WHERE assignee_id=:assignee ";
        var query = sql.sql("SELECT * FROM intervention " + where + "ORDER BY created_at DESC, id DESC LIMIT 100");
        if (assignee != null) query.param("assignee", assignee);
        return query.query(Intervention.class).list();
    }

    public Optional<Intervention> intervention(UUID id, boolean lock) {
        return sql.sql("SELECT * FROM intervention WHERE id=:id" + (lock ? " FOR UPDATE" : ""))
                .param("id", id).query(Intervention.class).optional();
    }

    public Intervention updateStatus(UUID id, InterventionStatus status) {
        return sql.sql("UPDATE intervention SET status=:status, updated_at=now() WHERE id=:id RETURNING *")
                .param("id", id).param("status", status.name()).query(Intervention.class).single();
    }

    public Report insertReport(UUID id, String subject, String content) {
        return sql.sql("""
                INSERT INTO intervention_report (id, intervention_id, author_id, content)
                VALUES (:id, :intervention, :author, :content) RETURNING *
                """).param("id", UUID.randomUUID()).param("intervention", id).param("author", subject)
                .param("content", content.strip()).query(Report.class).single();
    }

    public List<Report> reports(UUID id) {
        return sql.sql("""
                SELECT * FROM intervention_report WHERE intervention_id=:id ORDER BY created_at DESC, id DESC LIMIT 100
                """).param("id", id).query(Report.class).list();
    }

    public Prediction insertPrediction(UUID machineId, UUID measurementId, PredictionKind kind,
            String version, String result, String ai4iInput) {
        return sql.sql("""
                INSERT INTO prediction (id, measurement_id, machine_id, kind, model_version, result, ai4i_input)
                VALUES (:id, :measurement, :machine, :kind, :version, CAST(:result AS jsonb), CAST(:ai4i AS jsonb))
                RETURNING id, measurement_id, machine_id, kind, model_version, result::text AS result, created_at
                """).param("id", UUID.randomUUID()).param("measurement", measurementId, Types.OTHER)
                .param("machine", machineId).param("kind", kind.name())
                .param("version", version).param("result", result).param("ai4i", ai4iInput, Types.VARCHAR)
                .query(Prediction.class).single();
    }

    public List<Prediction> predictions(UUID machineId) {
        return sql.sql("""
                SELECT id, measurement_id, machine_id, kind, model_version, result::text AS result, created_at
                FROM prediction WHERE machine_id=:id ORDER BY created_at DESC, id DESC LIMIT 100
                """).param("id", machineId).query(Prediction.class).list();
    }
}
