package fr.maintenai.backend.dto;

import jakarta.validation.constraints.*;
import java.time.OffsetDateTime;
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

    public record Alert(UUID id, UUID measurementId, UUID machineId, String severity, String message,
            OffsetDateTime createdAt, OffsetDateTime acknowledgedAt, String acknowledgedBy) {}

    public record InterventionInput(@NotNull UUID alertId, @NotNull UUID assigneeId,
            @NotBlank @Size(max = 2000) String description) {}

    public enum InterventionStatus { PLANNED, IN_PROGRESS, COMPLETED }

    public record StatusInput(@NotNull InterventionStatus status) {}

    public record Intervention(UUID id, UUID alertId, UUID assigneeId, String description,
            InterventionStatus status, OffsetDateTime createdAt, OffsetDateTime updatedAt) {}

    public record ReportInput(@NotBlank @Size(max = 4000) String content) {}

    public record Report(UUID id, UUID interventionId, String authorId, String content, OffsetDateTime createdAt) {}

    public enum PredictionKind { FAILURE, ANOMALY, RUL }

    public record PredictionInput(@NotNull UUID machineId, @NotNull PredictionKind kind) {}

    public record Prediction(UUID id, UUID measurementId, UUID machineId, PredictionKind kind, String modelVersion,
            String result, OffsetDateTime createdAt) {}
}
