package fr.maintenai.backend.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import java.math.BigDecimal;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;

public final class MonitoringDtos {
    private MonitoringDtos() {}

    public record MeasurementInput(@NotNull UUID machineId, @NotNull @PastOrPresent OffsetDateTime measuredAt,
            @NotNull @DecimalMin("-100") @DecimalMax("1000") Double temperatureC,
            @NotNull @DecimalMin("0") @DecimalMax("1000") Double vibrationMmS,
            @NotNull @DecimalMin("0") @DecimalMax("10000") Double currentA,
            @NotNull @Min(0) @Max(1000000) Integer rotationalSpeedRpm) {}

    public record Measurement(UUID id, UUID machineId, OffsetDateTime measuredAt, double temperatureC,
            double vibrationMmS, double currentA, int rotationalSpeedRpm) {}

    public record Alert(UUID id, UUID measurementId, UUID predictionId, UUID machineId, String severity, String message,
            OffsetDateTime createdAt, OffsetDateTime acknowledgedAt, String acknowledgedBy) {}

    public record DashboardCounts(long machines, long activeMachines, long unavailableMachines,
            long maintenanceMachines, long disabledMachines, long recentMeasurements, long openAlerts,
            long openCriticalAlerts) {}

    public record Dashboard(DashboardCounts counts, List<Alert> recentAlerts) {}

    public record ModelUsage(PredictionKind kind, String modelVersion, long predictionCount,
            OffsetDateTime lastPredictionAt) {}

    public record BaselineStatus(boolean ready, BaselineEvaluation evaluation) {}

    public record BaselineEvaluation(String modelVersion, double threshold, int testRows,
            int failures, double precision, double recall, double f1) {}

    public record InterventionInput(@NotNull UUID alertId, @NotNull UUID assigneeId,
            @NotBlank @Size(max = 2000) String description, InterventionPriority priority) {
        public InterventionInput {
            if (priority == null) priority = InterventionPriority.NORMAL;
        }
    }

    public record Technician(UUID id, String name) {}

    public enum InterventionPriority { LOW, NORMAL, HIGH, URGENT }

    public enum InterventionStatus { PLANNED, IN_PROGRESS, COMPLETED }

    public record StatusInput(@NotNull InterventionStatus status) {}

    public record Intervention(UUID id, UUID alertId, UUID assigneeId, String description,
            InterventionPriority priority, String assigneeName, String machineType,
            InterventionStatus status, OffsetDateTime createdAt, OffsetDateTime updatedAt) {}

    public record ReportInput(@NotBlank @Size(max = 4000) String content,
            @PositiveOrZero @Digits(integer = 8, fraction = 3) BigDecimal flowBeforeLMin,
            @PositiveOrZero @Digits(integer = 8, fraction = 3) BigDecimal flowAfterLMin) {}

    public record Report(UUID id, UUID interventionId, String authorId, String content,
            BigDecimal flowBeforeLMin, BigDecimal flowAfterLMin, OffsetDateTime createdAt) {}

    public enum PredictionKind { FAILURE, ANOMALY, RUL }

    public record Ai4iInput(@NotNull @Pattern(regexp = "[LMH]") String productType,
            @NotNull @DecimalMin(value = "-273.15", inclusive = false) BigDecimal airTemperatureC,
            @NotNull @DecimalMin(value = "-273.15", inclusive = false) BigDecimal processTemperatureC,
            @NotNull @PositiveOrZero BigDecimal rotationalSpeedRpm,
            @NotNull @PositiveOrZero BigDecimal torqueNm,
            @NotNull @PositiveOrZero BigDecimal toolWearMin) {}

    public record PredictionInput(@NotNull UUID machineId, @NotNull PredictionKind kind, @Valid Ai4iInput ai4i) {}

    public record SimulationStepInput(@NotNull UUID runId, @NotNull @PositiveOrZero Long step) {}

    public record ReplayReference(@NotBlank @Size(max = 100) String session, @NotNull @PositiveOrZero Double seconds) {}

    public record MachineToolStepInput(@NotNull UUID runId, @NotNull @PositiveOrZero Long step,
            @NotNull @Valid Ai4iInput observation, @Valid ReplayReference chatter, @Valid ReplayReference spindle) {}

    public record Prediction(UUID id, UUID measurementId, UUID machineId, PredictionKind kind, String modelVersion,
            String result, OffsetDateTime createdAt, UUID simulationRunId, Long simulationStep, UUID simulationAlertId) {}

    public record SimulationStep(Prediction prediction, boolean alertChanged) {}
}
