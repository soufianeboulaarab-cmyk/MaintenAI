package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.MonitoringDtos.*;
import fr.maintenai.backend.repository.MonitoringRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientResponseException;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.net.http.HttpClient;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

import static fr.maintenai.backend.service.MonitoringException.Reason.*;

@Service
public class PredictionService {
    private final RestClient ml;
    private final MonitoringService monitoring;
    private final MonitoringRepository repository;
    private final ObjectMapper json;
    private final String evaluationPath;

    public PredictionService(@Value("${maintenai.ml.base-url}") String baseUrl,
            @Value("${maintenai.ml.ai4i-evaluation:}") String evaluationPath,
            MonitoringService monitoring, MonitoringRepository repository, ObjectMapper json) {
        var factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build());
        factory.setReadTimeout(Duration.ofSeconds(5));
        this.ml = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
        this.monitoring = monitoring;
        this.repository = repository;
        this.json = json;
        this.evaluationPath = evaluationPath;
    }

    public Prediction run(PredictionInput input) {
        UUID measurementId = null;
        Object payload;
        String ai4iInput = null;
        if (input.kind() == PredictionKind.FAILURE) {
            if (input.ai4i() == null) {
                throw new MonitoringException(CONFLICT, "La classification exige les six variables AI4I.");
            }
            monitoring.requireMachine(input.machineId());
            payload = input.ai4i();
            ai4iInput = json.writeValueAsString(input.ai4i());
        } else {
            if (input.ai4i() != null) {
                throw new MonitoringException(CONFLICT, "Le profil AI4I est réservé à la classification.");
            }
            Measurement reading = monitoring.measurements(input.machineId(), 1).stream().findFirst()
                    .orElseThrow(() -> new MonitoringException(CONFLICT, "Enregistre d’abord une mesure sur cet équipement."));
            measurementId = reading.id();
            payload = Map.of("machineId", reading.machineId(), "measuredAt", reading.measuredAt(),
                    "temperatureC", reading.temperatureC(), "vibrationMmS", reading.vibrationMmS(),
                    "currentA", reading.currentA(), "rotationalSpeedRpm", reading.rotationalSpeedRpm());
        }
        JsonNode result = predict(input.kind(), payload);
        return repository.insertPrediction(input.machineId(), measurementId, input.kind(),
                result.path("modelVersion").asText(), result.toString(), ai4iInput);
    }

    JsonNode predict(PredictionKind kind, Object payload) {
        JsonNode result;
        try {
            ml.get().uri("/ready").retrieve().toBodilessEntity();
            result = ml.post().uri("/predict/" + kind.name().toLowerCase(Locale.ROOT))
                    .body(payload)
                    .retrieve().body(JsonNode.class);
        } catch (ResourceAccessException exception) {
            throw new MonitoringException(UNAVAILABLE, "Le service ML ne répond pas.");
        } catch (RestClientResponseException exception) {
            if (exception.getStatusCode().value() == 503 || exception.getStatusCode().value() == 404) {
                throw new MonitoringException(UNAVAILABLE, "Aucun modèle compatible n’est disponible.");
            }
            throw new MonitoringException(UPSTREAM_FAILURE, "Le service ML a refusé la prédiction.");
        } catch (RestClientException exception) {
            throw new MonitoringException(UPSTREAM_FAILURE, "La réponse du service ML est illisible.");
        }
        if (result == null || !result.isObject() || !result.path("modelVersion").isString()
                || result.path("modelVersion").asText().isBlank()) {
            throw new MonitoringException(UPSTREAM_FAILURE, "Le service ML n’a pas fourni la version du modèle.");
        }
        if (kind == PredictionKind.FAILURE) {
            validateFailureResult(result);
        }
        return result;
    }

    private static void validateFailureResult(JsonNode result) {
        JsonNode score = result.path("failureScore");
        JsonNode threshold = result.path("decisionThreshold");
        JsonNode failure = result.path("failureClass");
        if (!isUnitScore(score) || !isUnitScore(threshold) || !failure.isIntegralNumber()
                || failure.asInt(-1) != (score.asDouble() >= threshold.asDouble() ? 1 : 0)) {
            throw new MonitoringException(UPSTREAM_FAILURE, "Résultat de classification AI4I invalide.");
        }
    }

    private static boolean isUnitScore(JsonNode value) {
        return value.isNumber() && value.asDouble() >= 0 && value.asDouble() <= 1;
    }

    public JsonNode machineToolAnomaly(Ai4iInput input) {
        try {
            var result = ml.post().uri("/predict/ai4i-thermal-anomaly").body(input)
                    .retrieve().body(JsonNode.class);
            if (result == null || !result.path("modelVersion").isString()
                    || !result.path("exceedsThreshold").isBoolean() || !result.path("residualC").isNumber()
                    || !result.path("thresholdC").isNumber() || !result.path("expectedGapC").isNumber()) {
                throw new MonitoringException(UPSTREAM_FAILURE, "Résultat thermique AI4I invalide.");
            }
            return result;
        } catch (ResourceAccessException exception) {
            throw new MonitoringException(UNAVAILABLE, "Le service ML ne répond pas.");
        } catch (RestClientResponseException exception) {
            if (exception.getStatusCode().value() == 503) {
                throw new MonitoringException(UNAVAILABLE, "Le détecteur thermique AI4I est indisponible.");
            }
            throw new MonitoringException(UPSTREAM_FAILURE, "Le service ML a refusé l’analyse thermique.");
        } catch (RestClientException exception) {
            throw new MonitoringException(UPSTREAM_FAILURE, "La réponse du service ML est illisible.");
        }
    }

    JsonNode machineToolWear(Ai4iInput observation, double v2Score) {
        try {
            var result = ml.post().uri("/predict/ai4i-wear")
                    .body(Map.of("observation", observation, "v2Score", v2Score))
                    .retrieve().body(JsonNode.class);
            if (result == null || !result.path("modelVersion").isString()
                    || !result.path("immediate").isBoolean() || !result.path("eligibleAtReset").isBoolean()) {
                throw new MonitoringException(UPSTREAM_FAILURE, "Résultat du détecteur d’usure invalide.");
            }
            return result;
        } catch (ResourceAccessException exception) {
            throw new MonitoringException(UNAVAILABLE, "Le service ML ne répond pas.");
        } catch (RestClientResponseException exception) {
            if (exception.getStatusCode().value() == 503 || exception.getStatusCode().value() == 404) {
                return null;
            }
            throw new MonitoringException(UPSTREAM_FAILURE, "Le service ML a refusé l’analyse d’usure.");
        } catch (RestClientException exception) {
            throw new MonitoringException(UPSTREAM_FAILURE, "La réponse du service ML est illisible.");
        }
    }

    public JsonNode pumpStep(long step) {
        if (step < 0) {
            throw new MonitoringException(NOT_FOUND, "Observation de pompe inconnue.");
        }
        try {
            var observation = ml.get().uri("/simulate/pump/{step}", step).retrieve().body(JsonNode.class);
            if (observation == null || !observation.isObject() || observation.path("sequence").asLong(-1) != step) {
                throw new MonitoringException(UPSTREAM_FAILURE, "Observation de pompe invalide.");
            }
            return observation;
        } catch (ResourceAccessException exception) {
            throw new MonitoringException(UNAVAILABLE, "Le service ML ne répond pas.");
        } catch (RestClientResponseException exception) {
            if (exception.getStatusCode().value() == 503) {
                throw new MonitoringException(UNAVAILABLE, "Le modèle ou le rejeu Motor 4 est indisponible.");
            }
            if (exception.getStatusCode().value() == 404) {
                throw new MonitoringException(NOT_FOUND, "Observation de pompe inconnue.");
            }
            throw new MonitoringException(UPSTREAM_FAILURE, "Le service ML a refusé le rejeu de la pompe.");
        } catch (RestClientException exception) {
            throw new MonitoringException(UPSTREAM_FAILURE, "La réponse du service ML est illisible.");
        }
    }

    public BaselineStatus baselineStatus() {
        boolean ready;
        try {
            ml.get().uri("/ready").retrieve().toBodilessEntity();
            ready = true;
        } catch (RestClientException exception) {
            ready = false;
        }
        return new BaselineStatus(ready, readEvaluation());
    }

    private BaselineEvaluation readEvaluation() {
        if (evaluationPath.isBlank()) {
            return null;
        }
        try (var stream = Files.newInputStream(Path.of(evaluationPath))) {
            JsonNode report = json.readTree(stream);
            if (report == null || !report.isObject()) {
                return null;
            }
            var test = report.path("test");
            var metrics = test.path("metrics");
            var version = report.path("model_version");
            var threshold = report.path("threshold");
            var precision = metrics.path("precision");
            var recall = metrics.path("recall");
            var f1 = metrics.path("f1");
            int rows = test.path("rows").asInt(-1);
            int failures = test.path("failures").asInt(-1);
            if (!version.isString() || version.asText().isBlank() || rows <= 0 || failures < 0 || failures > rows
                    || !isUnitScore(threshold) || !isUnitScore(precision) || !isUnitScore(recall) || !isUnitScore(f1)) {
                return null;
            }
            return new BaselineEvaluation(version.asText(), threshold.asDouble(), rows, failures,
                    precision.asDouble(), recall.asDouble(), f1.asDouble());
        } catch (IOException | JacksonException exception) {
            return null;
        }
    }

    public List<ModelUsage> modelUsage() {
        return repository.modelUsage();
    }

    public List<Prediction> history(UUID machine) {
        return repository.predictions(machine);
    }
}
