package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.MonitoringDtos.Technician;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import tools.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

import static fr.maintenai.backend.service.MonitoringException.Reason.UNAVAILABLE;

@Service
public class TechnicianDirectory {
    private static final int PAGE_SIZE = 100;
    private final RestClient keycloak;
    private final String realm;
    private final String clientId;
    private final String secret;

    public TechnicianDirectory(@Value("${maintenai.directory.url}") String url,
            @Value("${maintenai.directory.realm}") String realm,
            @Value("${maintenai.directory.client-id}") String clientId,
            @Value("${maintenai.directory.client-secret}") String secret) {
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(2000);
        factory.setReadTimeout(4000);
        this.keycloak = RestClient.builder().baseUrl(url).requestFactory(factory).build();
        this.realm = realm;
        this.clientId = clientId;
        this.secret = secret;
    }

    public List<Technician> activeTechnicians() {
        if (secret.isBlank()) throw new MonitoringException(UNAVAILABLE, "L’annuaire des techniciens n’est pas configuré.");
        try {
            var token = accessToken();
            var result = new ArrayList<Technician>();
            for (int first = 0; ; first += PAGE_SIZE) {
                var users = keycloak.get().uri("/admin/realms/{realm}/roles/TECHNICIAN/users?first={first}&max={max}",
                                realm, first, PAGE_SIZE).header(HttpHeaders.AUTHORIZATION, "Bearer " + token)
                        .retrieve().body(JsonNode.class);
                if (users == null || !users.isArray()) throw unavailable();
                for (var user : users) {
                    if (!user.path("enabled").asBoolean()) continue;
                    var name = (user.path("firstName").asText("") + " " + user.path("lastName").asText("")).strip();
                    result.add(new Technician(UUID.fromString(user.path("id").asText()),
                            name.isBlank() ? user.path("username").asText() : name));
                }
                if (users.size() < PAGE_SIZE) break;
            }
            return result.stream().distinct().sorted(Comparator.comparing(Technician::name, String.CASE_INSENSITIVE_ORDER)
                    .thenComparing(Technician::id)).toList();
        } catch (RestClientException | IllegalArgumentException failure) {
            throw unavailable();
        }
    }

    private String accessToken() {
        var form = new LinkedMultiValueMap<String, String>();
        form.add("grant_type", "client_credentials");
        var response = keycloak.post().uri("/realms/{realm}/protocol/openid-connect/token", realm)
                .headers(headers -> headers.setBasicAuth(clientId, secret))
                .contentType(MediaType.APPLICATION_FORM_URLENCODED).body(form).retrieve().body(JsonNode.class);
        if (response == null || response.path("access_token").asText().isBlank()) throw unavailable();
        return response.path("access_token").asText();
    }

    private MonitoringException unavailable() {
        return new MonitoringException(UNAVAILABLE, "Impossible de charger les techniciens depuis Keycloak.");
    }
}
