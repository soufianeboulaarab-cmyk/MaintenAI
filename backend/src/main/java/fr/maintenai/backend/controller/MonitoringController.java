package fr.maintenai.backend.controller;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import fr.maintenai.backend.service.MonitoringService;
import fr.maintenai.backend.service.PredictionService;
import fr.maintenai.backend.service.SimulationService;
import fr.maintenai.backend.service.TechnicianDirectory;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.HttpStatus;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;

import java.util.List;
import java.util.UUID;

@RestController
class MonitoringController {
    private final MonitoringService monitoring;
    private final PredictionService predictions;
    private final SimulationService simulations;
    private final TechnicianDirectory technicianDirectory;

    MonitoringController(MonitoringService monitoring, PredictionService predictions, SimulationService simulations,
            TechnicianDirectory technicianDirectory) {
        this.monitoring = monitoring;
        this.predictions = predictions;
        this.simulations = simulations;
        this.technicianDirectory = technicianDirectory;
    }

    @PostMapping("/api/measurements")
    @ResponseStatus(HttpStatus.CREATED)
    Measurement ingest(@Valid @RequestBody MeasurementInput input) {
        return monitoring.ingest(input);
    }

    @GetMapping("/api/machines/{id}/measurements")
    List<Measurement> measurements(@PathVariable UUID id, @RequestParam(defaultValue = "30") @Min(1) @Max(200) int limit) {
        return monitoring.measurements(id, limit);
    }

    @GetMapping("/api/dashboard")
    Dashboard dashboard() {
        return monitoring.dashboard();
    }

    @GetMapping("/api/simulations/pump/{step}")
    JsonNode pumpStep(@PathVariable long step) {
        return predictions.pumpStep(step);
    }

    @PostMapping("/api/simulations/{machineId}/pump")
    SimulationStep recordPumpStep(@PathVariable UUID machineId, @Valid @RequestBody SimulationStepInput input) {
        return simulations.pump(machineId, input);
    }

    @PostMapping("/api/simulations/{machineId}/machine-tool")
    SimulationStep recordMachineToolStep(@PathVariable UUID machineId, @Valid @RequestBody MachineToolStepInput input) {
        return simulations.machineTool(machineId, input);
    }

    @GetMapping("/api/predictions/baseline")
    BaselineStatus baselineStatus() {
        return predictions.baselineStatus();
    }

    @GetMapping("/api/predictions/models")
    List<ModelUsage> modelUsage() {
        return predictions.modelUsage();
    }

    @GetMapping("/api/alerts")
    List<Alert> alerts() {
        return monitoring.alerts();
    }

    @GetMapping("/api/alerts/{id}")
    Alert alert(@PathVariable UUID id) {
        return monitoring.alert(id);
    }

    @PatchMapping("/api/alerts/{id}/acknowledge")
    Alert acknowledge(@PathVariable UUID id, JwtAuthenticationToken identity) {
        return monitoring.acknowledge(id, identity.getToken().getSubject());
    }

    @GetMapping("/api/interventions")
    List<Intervention> interventions(JwtAuthenticationToken identity) {
        return monitoring.interventions(assigneeScope(identity));
    }

    @GetMapping("/api/technicians")
    List<Technician> technicians() {
        return technicianDirectory.activeTechnicians();
    }

    @PostMapping("/api/interventions")
    @ResponseStatus(HttpStatus.CREATED)
    Intervention plan(@Valid @RequestBody InterventionInput input) {
        return monitoring.plan(input);
    }

    @GetMapping("/api/interventions/{id}")
    Intervention intervention(@PathVariable UUID id, JwtAuthenticationToken identity) {
        return monitoring.intervention(id, assigneeScope(identity));
    }

    @PatchMapping("/api/interventions/{id}/status")
    Intervention status(@PathVariable UUID id, @Valid @RequestBody StatusInput input, JwtAuthenticationToken identity) {
        return monitoring.changeStatus(id, assigneeScope(identity), input.status());
    }

    @PostMapping("/api/interventions/{id}/reports")
    @ResponseStatus(HttpStatus.CREATED)
    Report report(@PathVariable UUID id, @Valid @RequestBody ReportInput input, JwtAuthenticationToken identity) {
        return monitoring.addReport(id, assigneeScope(identity), identity.getToken().getSubject(), input);
    }

    @GetMapping("/api/interventions/{id}/reports")
    List<Report> reports(@PathVariable UUID id, JwtAuthenticationToken identity) {
        return monitoring.reports(id, assigneeScope(identity));
    }

    @PostMapping("/api/predictions/run")
    @ResponseStatus(HttpStatus.CREATED)
    Prediction run(@Valid @RequestBody PredictionInput input) {
        return predictions.run(input);
    }

    @PostMapping("/api/simulations/machine-tool/anomaly")
    JsonNode machineToolAnomaly(@Valid @RequestBody Ai4iInput input) {
        return predictions.machineToolAnomaly(input);
    }

    @GetMapping("/api/machines/{id}/predictions")
    List<Prediction> history(@PathVariable UUID id) {
        return predictions.history(id);
    }

    private UUID assigneeScope(JwtAuthenticationToken identity) {
        boolean manager = identity.getAuthorities().stream().anyMatch(authority ->
                "ROLE_SUPER_ADMIN".equals(authority.getAuthority()) || "ROLE_MAINTENANCE_MANAGER".equals(authority.getAuthority()));
        return manager ? null : UUID.fromString(identity.getToken().getSubject());
    }
}
