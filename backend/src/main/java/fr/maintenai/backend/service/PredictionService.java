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
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.net.http.HttpClient;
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

    public PredictionService(@Value("${maintenai.ml.base-url}") String baseUrl,
            MonitoringService monitoring, MonitoringRepository repository, ObjectMapper json) {
        var factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build());
        factory.setReadTimeout(Duration.ofSeconds(5));
        this.ml = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
        this.monitoring = monitoring;
        this.repository = repository;
        this.json = json;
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
        JsonNode result;
        try {
            ml.get().uri("/ready").retrieve().toBodilessEntity();
            result = ml.post().uri("/predict/" + input.kind().name().toLowerCase(Locale.ROOT))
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
        if (input.kind() == PredictionKind.FAILURE) {
            validateFailureResult(result);
        }
        return repository.insertPrediction(input.machineId(), measurementId, input.kind(),
                result.path("modelVersion").asText(), result.toString(), ai4iInput);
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

    public List<Prediction> history(UUID machine) {
        return repository.predictions(machine);
    }
}
