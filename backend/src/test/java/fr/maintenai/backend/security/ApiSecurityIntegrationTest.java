package fr.maintenai.backend.security;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.when;

@EnabledIfEnvironmentVariable(named = "MAINTENAI_POSTGRES_TEST", matches = "true")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class ApiSecurityIntegrationTest {
    @LocalServerPort
    int port;

    @MockitoBean
    JwtDecoder decoder;

    private final HttpClient client = HttpClient.newHttpClient();

    @BeforeEach
    void configureRealmRoles() {
        allowToken("simulator", "TELEMETRY_INGEST");
        allowToken("analyst", "ANALYST");
        allowToken("industrial-admin", "INDUSTRIAL_ADMIN");
    }

    @Test
    void requiresAnAuthenticatedCallerForAlerts() throws Exception {
        assertThat(getAlerts(null)).isEqualTo(401);
        assertThat(getAlerts("analyst")).isEqualTo(200);
    }

    @Test
    void restrictsTheTelemetryAccountToIngestion() throws Exception {
        assertThat(getAlerts("simulator")).isEqualTo(403);
        // A valid request reaches the service and returns 404 for an unknown machine.
        assertThat(postMeasurement("simulator")).isEqualTo(404);
        assertThat(postMeasurement("industrial-admin")).isEqualTo(404);
        assertThat(postMeasurement("analyst")).isEqualTo(403);
    }

    private void allowToken(String token, String role) {
        when(decoder.decode(token)).thenReturn(Jwt.withTokenValue(token)
                .header("alg", "RS256")
                .subject(UUID.randomUUID().toString())
                .claim("realm_access", Map.of("roles", List.of(role)))
                .build());
    }

    private int getAlerts(String token) throws Exception {
        return send("/api/alerts", token, HttpRequest.BodyPublishers.noBody(), "GET");
    }

    private int postMeasurement(String token) throws Exception {
        var payload = """
                {
                    "machineId": "%s",
                    "measuredAt": "2025-01-01T00:00:00Z",
                    "temperatureC": 95,
                    "vibrationMmS": 3,
                    "currentA": 12,
                    "rotationalSpeedRpm": 1500
                }
                """.formatted(UUID.randomUUID());
        return send("/api/measurements", token, HttpRequest.BodyPublishers.ofString(payload), "POST");
    }

    private int send(String path, String token, HttpRequest.BodyPublisher body, String method) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .header("Content-Type", "application/json")
                .method(method, body);
        if (token != null) {
            request.header("Authorization", "Bearer " + token);
        }
        return client.send(request.build(), HttpResponse.BodyHandlers.discarding()).statusCode();
    }
}
