package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import fr.maintenai.backend.entity.IndustrialSite;
import fr.maintenai.backend.entity.Machine;
import fr.maintenai.backend.repository.IndustrialSiteRepository;
import fr.maintenai.backend.repository.MachineRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.when;

@EnabledIfEnvironmentVariable(named = "MAINTENAI_POSTGRES_TEST", matches = "true")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@Transactional
class MonitoringIntegrationTest {
    private static final String AI4I_MODEL_VERSION = "ai4i-random-forest-v2";

    @Autowired MonitoringService service;
    @Autowired IndustrialSiteRepository sites;
    @Autowired MachineRepository machines;
    @Autowired PredictionService predictions;
    @Autowired JdbcClient sql;
    @MockitoBean TechnicianDirectory directory;

    @Test
    @EnabledIfEnvironmentVariable(named = "MAINTENAI_AI4I_TEST", matches = "true")
    void storesAReplayFromFastApiAndReturnsItInMachineHistory() {
        var site = sites.save(new IndustrialSite("Atelier AI4I", "Casablanca", null));
        var machine = machines.saveAndFlush(new Machine(site, "AI4I-01", "Pompe", "Hydraulique"));
        var observation = new Ai4iInput("M", new BigDecimal("24.95"), new BigDecimal("35.45"),
                BigDecimal.valueOf(1551), new BigDecimal("42.8"), BigDecimal.ZERO);

        long priorUsage = predictions.modelUsage().stream()
                .filter(usage -> usage.modelVersion().equals(AI4I_MODEL_VERSION)
                        && usage.kind() == PredictionKind.FAILURE)
                .mapToLong(ModelUsage::predictionCount).sum();
        var prediction = predictions.run(new PredictionInput(machine.getId(), PredictionKind.FAILURE, observation));

        assertThat(prediction.measurementId()).isNull();
        assertThat(prediction.modelVersion()).isEqualTo(AI4I_MODEL_VERSION);
        assertThat(prediction.result()).contains("failureScore", "failureClass", "decisionThreshold");
        assertThat(predictions.history(machine.getId())).containsExactly(prediction);
        assertThat(predictions.modelUsage()).anySatisfy(usage -> {
            assertThat(usage.kind()).isEqualTo(PredictionKind.FAILURE);
            assertThat(usage.modelVersion()).isEqualTo(AI4I_MODEL_VERSION);
            assertThat(usage.predictionCount()).isEqualTo(priorUsage + 1);
            assertThat(usage.lastPredictionAt()).isNotNull();
        });
        assertThat(sql.sql("SELECT ai4i_input ->> 'airTemperatureC' FROM prediction WHERE id = :id")
                .param("id", prediction.id()).query(String.class).single()).isEqualTo("24.95");
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "MAINTENAI_AI4I_EVALUATION", matches = ".+")
    @EnabledIfEnvironmentVariable(named = "MAINTENAI_AI4I_TEST", matches = "true")
    void reportsReadinessAndReadsTheEvaluationProducedByMl() {
        var status = predictions.baselineStatus();
        assertThat(status.ready()).isTrue();
        assertThat(status.evaluation()).isNotNull();
        assertThat(status.evaluation().modelVersion()).isEqualTo(AI4I_MODEL_VERSION);
        assertThat(status.evaluation().threshold()).isEqualTo(0.21);
        assertThat(status.evaluation().testRows()).isEqualTo(2000);
        assertThat(status.evaluation().failures()).isEqualTo(39);
        assertThat(status.evaluation().f1()).isBetween(0.0, 1.0);
    }

    @Test
    void rejectsReplayOfTheSameInstantWithoutDuplicatingTheReadingOrAlert() {
        var site = sites.save(new IndustrialSite("Atelier rejeu", "Casablanca", null));
        var machine = machines.saveAndFlush(new Machine(site, "REPLAY-01", "Pompe", "Hydraulique"));
        var measuredAt = OffsetDateTime.now(ZoneOffset.UTC).minusSeconds(5).truncatedTo(ChronoUnit.SECONDS);
        var reading = service.ingest(new MeasurementInput(machine.getId(), measuredAt, 95.0, 3.0, 12.0, 1500));

        var replay = new MeasurementInput(machine.getId(), measuredAt.withOffsetSameInstant(ZoneOffset.ofHours(1)),
                76.0, 3.0, 12.0, 1500);
        assertThatThrownBy(() -> service.ingest(replay))
                .isInstanceOfSatisfying(MonitoringException.class,
                        error -> assertThat(error.reason()).isEqualTo(MonitoringException.Reason.CONFLICT));

        assertThat(service.measurements(machine.getId(), 30)).containsExactly(reading);
        assertThat(service.alerts()).filteredOn(alert -> alert.machineId().equals(machine.getId()))
                .singleElement().satisfies(alert -> {
                    assertThat(alert.measurementId()).isEqualTo(reading.id());
                    assertThat(alert.severity()).isEqualTo("CRITICAL");
                });
    }

    @Test
    void takesACriticalReadingThroughToACompletedIntervention() {
        var site = sites.save(new IndustrialSite("Atelier", "Casablanca", null));
        var machine = machines.saveAndFlush(new Machine(site, "MONITOR-01", "Pompe", "Hydraulique"));
        var before = service.dashboard().counts();
        var input = new MeasurementInput(machine.getId(), OffsetDateTime.now().minusSeconds(5),
                95.0, 3.0, 12.0, 1500);
        var measurement = service.ingest(input);
        assertThat(service.measurements(machine.getId(), 30)).extracting(Measurement::id).containsExactly(measurement.id());

        var alert = service.alerts().stream().filter(a -> a.measurementId().equals(measurement.id())).findFirst().orElseThrow();
        assertThat(alert.severity()).isEqualTo("CRITICAL");
        var after = service.dashboard();
        assertThat(after.counts().recentMeasurements()).isEqualTo(before.recentMeasurements() + 1);
        assertThat(after.counts().openAlerts()).isEqualTo(before.openAlerts() + 1);
        assertThat(after.counts().openCriticalAlerts()).isEqualTo(before.openCriticalAlerts() + 1);
        assertThat(after.recentAlerts()).extracting(Alert::id).contains(alert.id());
        var acknowledged = service.acknowledge(alert.id(), "manager");
        assertThat(service.dashboard().counts().openCriticalAlerts()).isEqualTo(before.openCriticalAlerts());
        assertThat(service.acknowledge(alert.id(), "another").acknowledgedBy()).isEqualTo(acknowledged.acknowledgedBy());

        UUID technician = UUID.randomUUID();
        when(directory.activeTechnicians()).thenReturn(List.of(new Technician(technician, "Technicien de recette")));
        var intervention = service.plan(new InterventionInput(alert.id(), technician, "Vérifier le refroidissement", null));
        assertThat(service.interventions(technician)).extracting(Intervention::id).containsExactly(intervention.id());
        assertThatThrownBy(() -> service.intervention(intervention.id(), UUID.randomUUID()))
                .isInstanceOf(MonitoringException.class);
        service.changeStatus(intervention.id(), technician, InterventionStatus.IN_PROGRESS);
        service.addReport(intervention.id(), technician, technician.toString(), new ReportInput("Contrôle effectué.", null, null));
        assertThat(service.changeStatus(intervention.id(), technician, InterventionStatus.COMPLETED).status())
                .isEqualTo(InterventionStatus.COMPLETED);
        assertThat(service.reports(intervention.id(), technician)).extracting(Report::content)
                .containsExactly("Contrôle effectué.");
    }
}
