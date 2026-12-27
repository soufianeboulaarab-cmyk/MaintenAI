package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import fr.maintenai.backend.repository.MonitoringRepository;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static fr.maintenai.backend.service.MonitoringException.Reason.*;

@Service
public class SimulationService {
    private static final Set<String> CNC_TYPES = Set.of("Tour CNC", "Fraiseuse CNC");
    private static final Map<String, String> PUMP_ANOMALIES = Map.of(
            "LOW_FLOW", "Baisse de débit", "HIGH_FLOW", "Hausse de débit",
            "HIGH_VIBRATION", "Hausse des vibrations");
    private static final String CNC_ALERT_MODEL = "ai4i-wear-delayed-physical-v1";
    private static final String AI4I_FAILURE = "Panne AI4I";
    private static final String PHYSICAL_FAILURE = "Panne confirmée par la puissance ou la surcharge";
    private static final String WEAR_FAILURE = "Panne d’usure confirmée au changement d’outil";
    private static final Set<String> FAILURES = Set.of("Cavitation", "Déséquilibre du rotor", AI4I_FAILURE,
            PHYSICAL_FAILURE, WEAR_FAILURE);
    private final PredictionService predictions;
    private final MonitoringRepository repository;
    private final ObjectMapper json;
    private final JsonNode replay;

    public SimulationService(PredictionService predictions, MonitoringRepository repository, ObjectMapper json,
            @Value("${MAINTENAI_CNC_REPLAY:}") String replayPath) {
        this.predictions = predictions;
        this.repository = repository;
        this.json = json;
        this.replay = readReplay(replayPath);
    }

    @Transactional
    public SimulationStep pump(UUID machine, SimulationStepInput input) {
        var prior = previous(machine, input.runId(), input.step(), Set.of("Pompe centrifuge"));
        if (prior != null && prior.simulationStep() == input.step().longValue()) return new SimulationStep(prior, false);
        var result = (ObjectNode) predictions.pumpStep(input.step());
        var prediction = result.path("prediction");
        var detections = new LinkedHashSet<String>();
        switch (prediction.path("condition").asText()) {
            case "healthy" -> { }
            case "cavitation" -> detections.add("Cavitation");
            case "unbalance" -> detections.add("Déséquilibre du rotor");
            default -> throw new MonitoringException(UPSTREAM_FAILURE, "Prédiction Motor 4 invalide.");
        }
        if (!prediction.path("modelVersion").isString() || !result.path("anomaly").path("types").isArray()) {
            throw new MonitoringException(UPSTREAM_FAILURE, "Prédiction Motor 4 incomplète.");
        }
        for (var type : result.path("anomaly").path("types")) {
            var label = PUMP_ANOMALIES.get(type.asText());
            if (label == null) throw new MonitoringException(UPSTREAM_FAILURE, "Anomalie de pompe inconnue.");
            detections.add(label);
        }
        return store(machine, input.runId(), input.step(), prediction.path("modelVersion").asText(),
                result, null, prior, detections);
    }

    @Transactional
    public SimulationStep machineTool(UUID machine, MachineToolStepInput input) {
        var prior = previous(machine, input.runId(), input.step(), CNC_TYPES);
        if (prior != null && prior.simulationStep() == input.step().longValue()) return new SimulationStep(prior, false);
        var result = (ObjectNode) predictions.predict(PredictionKind.FAILURE, input.observation());
        var model = result.path("modelVersion").asText();
        if (!model.equals("ai4i-random-forest-v2") || result.path("decisionThreshold").asDouble() != 0.21) {
            throw new MonitoringException(UNAVAILABLE, "La Random Forest V2 au seuil de 0,21 est indisponible.");
        }
        JsonNode thermal = null;
        try {
            thermal = predictions.machineToolAnomaly(input.observation());
        } catch (MonitoringException error) {
            if (error.reason() != UNAVAILABLE) throw error;
        }
        var chatter = replayCut("chatter", input.chatter());
        var spindle = replayCut("spindle", input.spindle());
        var previousResult = prior == null ? null : (ObjectNode) json.readTree(prior.result());
        boolean confirmed = thermal != null && thermal.path("exceedsThreshold").asBoolean()
                && previousResult != null && previousResult.path("thermal").path("exceedsThreshold").asBoolean();
        var detections = new LinkedHashSet<String>();
        var candidate = predictions.machineToolWear(input.observation(), result.path("failureScore").asDouble());
        if (candidate == null || !candidate.path("modelVersion").asText().equals(CNC_ALERT_MODEL)
                || !candidate.path("rescuedByPhysicalRule").isBoolean()) {
            throw new MonitoringException(UNAVAILABLE, "Le détecteur différé avec contrôle de puissance et de surcharge est indisponible.");
        }
        if (candidate.path("immediate").asBoolean()) {
            detections.add(candidate.path("rescuedByPhysicalRule").asBoolean() ? PHYSICAL_FAILURE : AI4I_FAILURE);
        }
        if (confirmed) detections.add("Dérive thermique");
        if (chatter != null && chatter.path("alert").asBoolean()) detections.add("Broutement");
        if (spindle != null && spindle.path("alert").asBoolean()) detections.add("Vibration anormale de la broche");
        result.set("thermal", thermal);
        result.set("chatter", chatter);
        result.set("spindle", spindle);
        result.put("thermalAlert", confirmed);
        result.put("toolWearMin", input.observation().toolWearMin());
        result.set("wearCandidate", candidate);
        var finalized = finalizeWear(prior, previousResult, input.observation());
        SimulationStep delayed = null;
        if (finalized != null && finalized.path("rescuedAtReset").asBoolean()
                && CNC_ALERT_MODEL.equals(prior.modelVersion())) {
            delayed = publishDelayedWear(prior, previousResult);
            prior = delayed.prediction();
            finalized.put("alertId", prior.simulationAlertId().toString());
        }
        result.set("wearPreviousDecision", finalized);
        var recorded = store(machine, input.runId(), input.step(), CNC_ALERT_MODEL, result,
                json.writeValueAsString(input.observation()), prior, detections);
        return new SimulationStep(recorded.prediction(), recorded.alertChanged() || (delayed != null && delayed.alertChanged()));
    }

    private ObjectNode finalizeWear(Prediction prior, JsonNode previous, Ai4iInput current) {
        if (previous == null || !previous.path("wearCandidate").isObject()) return null;
        var candidate = previous.path("wearCandidate");
        boolean reset = current.toolWearMin().compareTo(previous.path("toolWearMin").decimalValue()) < 0;
        boolean immediate = candidate.path("immediate").asBoolean();
        boolean rescued = reset && candidate.path("eligibleAtReset").asBoolean() && !immediate;
        return json.createObjectNode().put("step", prior.simulationStep())
                .put("alert", immediate || rescued).put("rescuedAtReset", rescued);
    }

    private SimulationStep publishDelayedWear(Prediction prior, ObjectNode previousResult) {
        previousResult.put("wearConfirmedAtReset", true);
        ((ArrayNode) previousResult.path("detections")).add(WEAR_FAILURE);
        repository.updateSimulationPredictionResult(prior.id(), previousResult.toString());
        UUID alert = prior.simulationAlertId();
        if (alert == null && prior.simulationStep() > 0) {
            alert = repository.simulationPrediction(prior.machineId(), prior.simulationRunId(), prior.simulationStep() - 1)
                    .map(Prediction::simulationAlertId).orElse(null);
        }
        return linkAlert(prior, alert, Set.of(WEAR_FAILURE));
    }

    private Prediction previous(UUID machine, UUID run, long step, Set<String> types) {
        var type = repository.lockActiveMachineType(machine)
                .orElseThrow(() -> new MonitoringException(NOT_FOUND, "Équipement actif introuvable."));
        if (!types.contains(type)) throw new MonitoringException(CONFLICT, "Profil de simulation incompatible.");
        var latest = repository.latestSimulationPrediction(machine, run).orElse(null);
        if (latest != null && step <= latest.simulationStep()) {
            if (step == latest.simulationStep()) return latest;
            return repository.simulationPrediction(machine, run, step).orElseThrow();
        }
        if (step != (latest == null ? 0 : latest.simulationStep() + 1)) {
            throw new MonitoringException(CONFLICT, "Observation de simulation reçue hors séquence.");
        }
        return latest;
    }

    private SimulationStep store(UUID machine, UUID run, long step, String version, ObjectNode result,
            String ai4i, Prediction prior, Set<String> detections) {
        var labels = result.putArray("detections");
        detections.forEach(labels::add);
        var prediction = repository.insertSimulationPrediction(machine, run, step, version, result.toString(), ai4i);
        if (detections.isEmpty()) return new SimulationStep(prediction, false);
        return linkAlert(prediction, prior == null ? null : prior.simulationAlertId(), detections);
    }

    private SimulationStep linkAlert(Prediction prediction, UUID alert, Set<String> detections) {
        boolean changed = false;
        if (alert == null) {
            alert = repository.insertSimulationAlert(prediction, severity(detections), message(detections),
                    json.writeValueAsString(detections));
            changed = true;
        } else {
            var accumulated = new LinkedHashSet<String>();
            json.readTree(repository.simulationAlertTypes(alert)).forEach(label -> accumulated.add(label.asText()));
            if (accumulated.addAll(detections)) {
                repository.updateSimulationAlert(alert, severity(accumulated), message(accumulated),
                        json.writeValueAsString(accumulated));
                changed = true;
            }
        }
        return new SimulationStep(repository.linkSimulationAlert(prediction.id(), alert), changed);
    }

    private String severity(Set<String> detections) {
        return detections.stream().anyMatch(FAILURES::contains) ? "CRITICAL" : "WARNING";
    }

    private String message(Set<String> detections) {
        return "Simulation · " + String.join(" · ", detections);
    }

    private JsonNode replayCut(String channel, ReplayReference reference) {
        if (reference == null) return null;
        for (var cut : replay.path(channel)) {
            if (cut.path("session").asText().equals(reference.session())
                    && Double.compare(cut.path("seconds").asDouble(), reference.seconds()) == 0) return cut;
        }
        throw new MonitoringException(CONFLICT, "Observation de rejeu CNC inconnue du serveur.");
    }

    private JsonNode readReplay(String path) {
        if (!path.isBlank() && Files.isRegularFile(Path.of(path))) {
            try (var stream = Files.newInputStream(Path.of(path))) {
                return json.readTree(stream);
            } catch (IOException | tools.jackson.core.JacksonException error) {
                LoggerFactory.getLogger(SimulationService.class).warn("Rejeu CNC illisible", error);
            }
        }
        return json.createObjectNode();
    }
}
