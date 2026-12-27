package fr.maintenai.backend.security;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.when;

@EnabledIfEnvironmentVariable(named = "MAINTENAI_POSTGRES_TEST", matches = "true")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class SimulationWorkflowIntegrationTest {
    private static final UUID TECHNICIAN = UUID.randomUUID();
    private static HttpServer ml;
    private static final ObjectMapper STUB_JSON = new ObjectMapper();

    @LocalServerPort int port;
    @Autowired ObjectMapper json;
    @MockitoBean JwtDecoder decoder;
    private final HttpClient client = HttpClient.newHttpClient();

    @DynamicPropertySource
    static void settings(DynamicPropertyRegistry registry) throws IOException {
        ml = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        ml.createContext("/ready", exchange -> reply(exchange, Map.of("status", "ready")));
        ml.createContext("/realms/maintenai/protocol/openid-connect/token", exchange ->
                reply(exchange, Map.of("access_token", "directory-test-token")));
        ml.createContext("/admin/realms/maintenai/roles/TECHNICIAN/users", exchange -> {
            assertThat(exchange.getRequestHeaders().getFirst("Authorization")).isEqualTo("Bearer directory-test-token");
            reply(exchange, List.of(Map.of("id", TECHNICIAN, "firstName", "Alex", "lastName", "Maintenance", "enabled", true),
                    Map.of("id", UUID.randomUUID(), "username", "disabled", "enabled", false)));
        });
        ml.createContext("/simulate/pump/", exchange -> {
            var path = exchange.getRequestURI().getPath();
            long step = Long.parseLong(path.substring(path.lastIndexOf('/') + 1));
            var condition = step == 1 || step == 2 ? "cavitation" : "healthy";
            var types = step == 2 ? List.of("LOW_FLOW", "HIGH_VIBRATION")
                    : step == 4 ? List.of("LOW_FLOW") : List.of();
            reply(exchange, Map.of("sequence", step, "flowLMin", 28, "prediction",
                    Map.of("condition", condition, "score", .9, "modelVersion", "nln-emp-motor4-random-forest-v1"),
                    "anomaly", Map.of("types", types)));
        });
        ml.createContext("/predict/failure", exchange -> {
            boolean failure = STUB_JSON.readTree(exchange.getRequestBody()).path("torqueNm").asInt() >= 65;
            reply(exchange, Map.of("modelVersion", "ai4i-random-forest-v2", "decisionThreshold", .21,
                    "failureScore", failure ? .88 : .05, "failureClass", failure ? 1 : 0));
        });
        ml.createContext("/predict/ai4i-thermal-anomaly", exchange -> {
            boolean high = STUB_JSON.readTree(exchange.getRequestBody()).path("processTemperatureC").asInt() >= 39;
            reply(exchange, Map.of("modelVersion", "test-thermal", "expectedGapC", 10,
                    "thresholdC", 2, "residualC", high ? 5 : 0, "exceedsThreshold", high));
        });
        ml.createContext("/predict/ai4i-wear", exchange -> {
            var payload = STUB_JSON.readTree(exchange.getRequestBody());
            var observation = payload.path("observation");
            boolean guard = observation.path("torqueNm").asInt() == 65 && payload.path("v2Score").asDouble() >= .21;
            reply(exchange, Map.of("modelVersion", "ai4i-wear-delayed-physical-v1", "immediate", guard,
                    "rescuedByPhysicalRule", guard,
                    "eligibleAtReset", observation.path("toolWearMin").asInt() >= 200));
        });
        ml.start();
        registry.add("maintenai.ml.base-url", () -> "http://127.0.0.1:" + ml.getAddress().getPort());
        registry.add("maintenai.directory.url", () -> "http://127.0.0.1:" + ml.getAddress().getPort());
        registry.add("maintenai.directory.client-secret", () -> "isolated-test-secret");
        registry.add("MAINTENAI_CNC_REPLAY", () -> "src/test/resources/simulation-replay.json");
    }

    @AfterAll
    static void stopMl() {
        if (ml != null) ml.stop(0);
    }

    @Test
    void pumpRecordsEachStepAndEnrichesOneAlertUntilRecovery() throws Exception {
        roles();
        var machine = createMachine("Pompe centrifuge");
        var path = "/api/simulations/" + machine + "/pump";
        var run = UUID.randomUUID();
        assertThat(send("POST", path, "technician", Map.of("runId", run, "step", 0)).statusCode()).isEqualTo(403);
        assertThat(send("POST", path, "analyst", Map.of("runId", run, "step", 2)).statusCode()).isEqualTo(409);
        assertThat(step(path, run, 0).path("prediction").path("simulationAlertId").isNull()).isTrue();
        var start = step(path, run, 1);
        var alert = start.path("prediction").path("simulationAlertId").asText();
        assertThat(start.path("alertChanged").asBoolean()).isTrue();
        var enriched = step(path, run, 2);
        assertThat(enriched.path("prediction").path("simulationAlertId").asText()).isEqualTo(alert);
        var duplicate = step(path, run, 1);
        assertThat(duplicate.path("prediction").path("id")).isEqualTo(start.path("prediction").path("id"));
        assertThat(duplicate.path("alertChanged").asBoolean()).isFalse();
        assertThat(step(path, run, 3).path("prediction").path("simulationAlertId").isNull()).isTrue();
        assertThat(step(path, run, 4).path("prediction").path("simulationAlertId").asText()).isNotEqualTo(alert);
        var detail = body("GET", "/api/alerts/" + alert, "analyst", null, 200);
        assertThat(detail.path("predictionId")).isEqualTo(start.path("prediction").path("id"));
        assertThat(detail.path("measurementId").isNull()).isTrue();
        assertThat(detail.path("severity").asText()).isEqualTo("CRITICAL");
        assertThat(detail.path("message").asText()).contains("Cavitation", "Baisse de débit", "Hausse des vibrations");
        assertThat(body("GET", "/api/machines/" + machine + "/predictions", "analyst", null, 200).size()).isEqualTo(5);
        completeIntervention(alert, true);
    }

    @ParameterizedTest
    @ValueSource(strings = {"Tour CNC", "Fraiseuse CNC"})
    void cncTakesPowerAndOverloadConfirmationAndAnomaliesThroughAnIntervention(String type) throws Exception {
        roles();
        var machine = createMachine(type);
        var path = "/api/simulations/" + machine + "/machine-tool";
        var run = UUID.randomUUID();
        var input = json.createObjectNode().put("runId", run.toString()).put("step", 0);
        var observation = input.putObject("observation").put("productType", "M").put("airTemperatureC", 24)
                .put("processTemperatureC", 39).put("rotationalSpeedRpm", 1550).put("torqueNm", 66).put("toolWearMin", 20);
        var v2Only = body("POST", path, "analyst", input, 200).path("prediction");
        assertThat(json.readTree(v2Only.path("result").asText()).path("failureClass").asInt()).isEqualTo(1);
        assertThat(v2Only.path("simulationAlertId").isNull()).isTrue();
        observation.put("torqueNm", 40);
        input.put("step", 1);
        input.putObject("chatter").put("session", "unknown").put("seconds", 3.5);
        assertThat(send("POST", path, "analyst", input).statusCode()).isEqualTo(409);
        input.putObject("chatter").put("session", "test-cut").put("seconds", 3.5);
        input.putObject("spindle").put("session", "test-cut").put("seconds", 3.5);
        var predicted = body("POST", path, "analyst", input, 200).path("prediction");
        var alert = predicted.path("simulationAlertId").asText();
        assertThat(json.readTree(predicted.path("result").asText()).path("thermalAlert").asBoolean()).isTrue();
        var initialAlert = body("GET", "/api/alerts/" + alert, "analyst", null, 200);
        assertThat(initialAlert.path("severity").asText()).isEqualTo("WARNING");
        assertThat(initialAlert.path("message").asText()).contains("Dérive thermique", "Broutement", "Vibration anormale");

        observation.put("processTemperatureC", 34).put("torqueNm", 65);
        input.remove("chatter");
        input.remove("spindle");
        input.put("step", 2);
        assertThat(body("POST", path, "analyst", input, 200).path("prediction").path("simulationAlertId").asText())
                .isEqualTo(alert);
        var upgraded = body("GET", "/api/alerts/" + alert, "analyst", null, 200);
        assertThat(upgraded.path("severity").asText()).isEqualTo("CRITICAL");
        assertThat(upgraded.path("message").asText()).contains("Panne confirmée par la puissance ou la surcharge");
        assertThat(upgraded.path("machineId").asText()).isEqualTo(machine);

        input.put("step", 3);
        observation.put("torqueNm", 40);
        assertThat(body("POST", path, "analyst", input, 200).path("prediction").path("simulationAlertId").isNull())
                .isTrue();
        input.put("step", 4);
        observation.put("torqueNm", 65);
        var standalone = body("POST", path, "analyst", input, 200);
        var newAlert = standalone.path("prediction").path("simulationAlertId").asText();
        assertThat(newAlert).isNotBlank().isNotEqualTo(alert);
        assertThat(standalone.path("alertChanged").asBoolean()).isTrue();
        var created = body("GET", "/api/alerts/" + newAlert, "analyst", null, 200);
        assertThat(created.path("predictionId")).isEqualTo(standalone.path("prediction").path("id"));
        assertThat(created.path("severity").asText()).isEqualTo("CRITICAL");
        completeIntervention(newAlert);
    }

    private JsonNode step(String path, UUID run, int step) throws Exception {
        return body("POST", path, "analyst", Map.of("runId", run, "step", step), 200);
    }

    @ParameterizedTest
    @ValueSource(strings = {"Tour CNC", "Fraiseuse CNC"})
    void cncTakesWearConfirmedOnThePreviousCutThroughAnIntervention(String type) throws Exception {
        roles();
        var machine = createMachine(type);
        var path = "/api/simulations/" + machine + "/machine-tool";
        var input = json.createObjectNode().put("runId", UUID.randomUUID().toString()).put("step", 0);
        var observation = input.putObject("observation").put("productType", "M").put("airTemperatureC", 24)
                .put("processTemperatureC", 34).put("rotationalSpeedRpm", 1550).put("torqueNm", 40).put("toolWearMin", 209);
        var first = body("POST", path, "analyst", input, 200).path("prediction");
        var firstResult = json.readTree(first.path("result").asText());
        assertThat(firstResult.path("wearCandidate").path("eligibleAtReset").asBoolean()).isTrue();
        assertThat(firstResult.path("wearPreviousDecision").isNull()).isTrue();

        input.put("step", 1);
        observation.put("toolWearMin", 212);
        var second = body("POST", path, "analyst", input, 200).path("prediction");
        assertThat(second.path("simulationAlertId").isNull()).isTrue();
        assertThat(json.readTree(second.path("result").asText()).path("wearPreviousDecision").path("alert").asBoolean())
                .isFalse();

        input.put("step", 2);
        observation.put("toolWearMin", 0);
        var recorded = body("POST", path, "analyst", input, 200);
        assertThat(recorded.path("alertChanged").asBoolean()).isTrue();
        var replacement = recorded.path("prediction");
        var finalized = json.readTree(replacement.path("result").asText()).path("wearPreviousDecision");
        assertThat(finalized.path("step").asLong()).isEqualTo(1);
        assertThat(finalized.path("alert").asBoolean()).isTrue();
        assertThat(finalized.path("rescuedAtReset").asBoolean()).isTrue();
        assertThat(replacement.path("simulationAlertId").isNull()).isTrue();
        var alert = finalized.path("alertId").asText();
        var detail = body("GET", "/api/alerts/" + alert, "analyst", null, 200);
        assertThat(detail.path("predictionId")).isEqualTo(second.path("id"));
        assertThat(detail.path("machineId").asText()).isEqualTo(machine);
        assertThat(detail.path("severity").asText()).isEqualTo("CRITICAL");
        assertThat(detail.path("message").asText()).contains("Panne d’usure confirmée au changement d’outil");
        var retry = body("POST", path, "analyst", input, 200);
        assertThat(retry.path("prediction")).isEqualTo(replacement);
        assertThat(retry.path("alertChanged").asBoolean()).isFalse();
        input.put("step", 1);
        var previous = body("POST", path, "analyst", input, 200).path("prediction");
        assertThat(previous.path("simulationAlertId").asText()).isEqualTo(alert);
        assertThat(json.readTree(previous.path("result").asText()).path("wearConfirmedAtReset").asBoolean()).isTrue();
        completeIntervention(alert);
    }

    private void completeIntervention(String alert) throws Exception {
        completeIntervention(alert, false);
    }

    private void completeIntervention(String alert, boolean pump) throws Exception {
        assertThat(body("PATCH", "/api/alerts/" + alert + "/acknowledge", "manager", Map.of(), 200)
                .path("acknowledgedAt").isNull()).isFalse();
        var technicians = body("GET", "/api/technicians", "manager", null, 200);
        assertThat(technicians.size()).isEqualTo(1);
        assertThat(technicians.get(0).path("id").asText()).isEqualTo(TECHNICIAN.toString());
        assertThat(send("GET", "/api/technicians", "technician", null).statusCode()).isEqualTo(403);
        body("POST", "/api/interventions", "manager", Map.of("alertId", alert,
                "assigneeId", UUID.randomUUID(), "priority", "HIGH", "description", "Assignee invalide"), 400);
        var planned = body("POST", "/api/interventions", "manager", Map.of("alertId", alert,
                "assigneeId", TECHNICIAN, "priority", "HIGH", "description", "Contrôler l’équipement simulé"), 201);
        var path = "/api/interventions/" + planned.path("id").asText();
        assertThat(planned.path("alertId").asText()).isEqualTo(alert);
        assertThat(planned.path("priority").asText()).isEqualTo("HIGH");
        assertThat(planned.path("assigneeName").asText()).isEqualTo("Alex Maintenance");
        body("PATCH", path + "/status", "technician", Map.of("status", "IN_PROGRESS"), 200);
        var report = Map.of("content", "Contrôle de simulation terminé");
        if (pump) {
            body("POST", path + "/reports", "technician", report, 400);
            body("POST", path + "/reports", "technician", Map.of("content", "Contrôle de simulation terminé",
                    "flowBeforeLMin", 28, "flowAfterLMin", 32.5), 201);
            var saved = body("GET", path + "/reports", "technician", null, 200).get(0);
            assertThat(saved.path("flowBeforeLMin").asDouble()).isEqualTo(28);
            assertThat(saved.path("flowAfterLMin").asDouble()).isEqualTo(32.5);
        } else {
            body("POST", path + "/reports", "technician", report, 201);
        }
        assertThat(body("PATCH", path + "/status", "technician", Map.of("status", "COMPLETED"), 200)
                .path("status").asText()).isEqualTo("COMPLETED");
    }

    private String createMachine(String type) throws Exception {
        var site = body("POST", "/api/sites", "manager", Map.of("name", "Atelier " + UUID.randomUUID(),
                "location", "Casablanca"), 201);
        return body("POST", "/api/machines", "manager", Map.of("siteId", site.path("id").asText(),
                "name", type, "serialNumber", UUID.randomUUID(), "type", type, "status", "ACTIVE"), 201)
                .path("id").asText();
    }

    private void roles() {
        role("manager", "SUPER_ADMIN", UUID.randomUUID());
        role("analyst", "ANALYST", UUID.randomUUID());
        role("technician", "TECHNICIAN", TECHNICIAN);
    }

    private void role(String token, String role, UUID subject) {
        when(decoder.decode(token)).thenReturn(Jwt.withTokenValue(token).header("alg", "RS256")
                .subject(subject.toString()).claim("realm_access", Map.of("roles", List.of(role))).build());
    }

    private JsonNode body(String method, String path, String role, Object payload, int status) throws Exception {
        var response = send(method, path, role, payload);
        assertThat(response.statusCode()).as("%s %s %s", method, path, response.body()).isEqualTo(status);
        return json.readTree(response.body());
    }

    private HttpResponse<String> send(String method, String path, String role, Object payload) throws Exception {
        var data = payload == null ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofString(json.writeValueAsString(payload));
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .header("Content-Type", "application/json").header("Authorization", "Bearer " + role)
                .method(method, data).build();
        return client.send(request, HttpResponse.BodyHandlers.ofString());
    }

    private static void reply(com.sun.net.httpserver.HttpExchange exchange, Object body) throws IOException {
        byte[] bytes = STUB_JSON.writeValueAsString(body).getBytes(StandardCharsets.UTF_8);
        try (exchange) {
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, bytes.length);
            exchange.getResponseBody().write(bytes);
        }
    }
}
