package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import fr.maintenai.backend.repository.MachineRepository;
import fr.maintenai.backend.repository.MonitoringRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.UUID;

import static fr.maintenai.backend.service.MonitoringException.Reason.*;

@Service
public class MonitoringService {
    private final MonitoringRepository monitoring;
    private final MachineRepository machines;
    private final TechnicianDirectory directory;

    public MonitoringService(MonitoringRepository monitoring, MachineRepository machines, TechnicianDirectory directory) {
        this.monitoring = monitoring;
        this.machines = machines;
        this.directory = directory;
    }

    @Transactional
    public Measurement ingest(MeasurementInput input) {
        requireMachine(input.machineId());
        Measurement reading = monitoring.insertMeasurement(input).orElseThrow(() ->
                new MonitoringException(CONFLICT, "Une mesure existe déjà pour cet équipement à cet instant."));
        if (reading.temperatureC() >= 90 || reading.vibrationMmS() >= 10) {
            monitoring.insertAlert(reading, "CRITICAL", "Seuil critique de température ou vibration dépassé.");
        } else if (reading.temperatureC() >= 75 || reading.vibrationMmS() >= 6) {
            monitoring.insertAlert(reading, "WARNING", "Seuil de vigilance de température ou vibration dépassé.");
        }
        return reading;
    }

    public List<Measurement> measurements(UUID machine, int limit) {
        requireMachine(machine);
        return monitoring.measurements(machine, limit);
    }

    @Transactional(readOnly = true)
    public Dashboard dashboard() {
        return new Dashboard(monitoring.dashboardCounts(), monitoring.recentAlerts(5));
    }

    public List<Alert> alerts() {
        return monitoring.alerts();
    }

    public Alert alert(UUID id) {
        return monitoring.alert(id).orElseThrow(() -> new MonitoringException(NOT_FOUND, "Alerte introuvable."));
    }

    public Alert acknowledge(UUID id, String subject) {
        return monitoring.acknowledge(id, subject)
                .orElseThrow(() -> new MonitoringException(NOT_FOUND, "Alerte introuvable."));
    }

    @Transactional
    public Intervention plan(InterventionInput input) {
        var technician = directory.activeTechnicians().stream().filter(person -> person.id().equals(input.assigneeId()))
                .findFirst().orElseThrow(() -> new MonitoringException(INVALID_INPUT, "Sélectionne un technicien actif."));
        alert(input.alertId());
        return monitoring.insertIntervention(input, technician.name()).orElseThrow(() ->
                new MonitoringException(CONFLICT, "Cette alerte a déjà une intervention."));
    }

    public List<Intervention> interventions(UUID restrictedTo) {
        return monitoring.interventions(restrictedTo);
    }

    public Intervention intervention(UUID id, UUID restrictedTo) {
        return visibleIntervention(id, restrictedTo, false);
    }

    @Transactional
    public Intervention changeStatus(UUID id, UUID restrictedTo, InterventionStatus next) {
        Intervention intervention = visibleIntervention(id, restrictedTo, true);
        if (intervention.status() == next) {
            return intervention;
        }
        if ((intervention.status() == InterventionStatus.PLANNED && next == InterventionStatus.IN_PROGRESS)
                || (intervention.status() == InterventionStatus.IN_PROGRESS && next == InterventionStatus.COMPLETED)) {
            return monitoring.updateStatus(id, next);
        }
        throw new MonitoringException(CONFLICT, "Ce changement de statut n’est pas permis.");
    }

    @Transactional
    public Report addReport(UUID id, UUID restrictedTo, String subject, ReportInput input) {
        var intervention = visibleIntervention(id, restrictedTo, true);
        boolean hasBefore = input.flowBeforeLMin() != null;
        boolean hasAfter = input.flowAfterLMin() != null;
        if (hasBefore != hasAfter || ("Pompe centrifuge".equals(intervention.machineType()) && !hasBefore)) {
            throw new MonitoringException(INVALID_INPUT, "Renseigne les débits avant et après intervention.");
        }
        return monitoring.insertReport(id, subject, input);
    }

    public List<Report> reports(UUID id, UUID restrictedTo) {
        visibleIntervention(id, restrictedTo, false);
        return monitoring.reports(id);
    }

    private Intervention visibleIntervention(UUID id, UUID restrictedTo, boolean lock) {
        return monitoring.intervention(id, lock)
                .filter(item -> restrictedTo == null || restrictedTo.equals(item.assigneeId()))
                .orElseThrow(() -> new MonitoringException(NOT_FOUND, "Intervention introuvable."));
    }

    void requireMachine(UUID machine) {
        if (!machines.existsById(machine)) {
            throw new MonitoringException(NOT_FOUND, "Équipement introuvable.");
        }
    }
}
