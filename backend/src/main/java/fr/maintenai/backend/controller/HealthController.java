package fr.maintenai.backend.controller;

import fr.maintenai.backend.service.HealthService;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
class HealthController {
    private final HealthService healthService;

    HealthController(HealthService healthService) {
        this.healthService = healthService;
    }

    @GetMapping({"/health", "/api/health"})
    HealthResponse health() {
        return new HealthResponse("ok", "backend");
    }

    @GetMapping({"/ready", "/api/ready"})
    ResponseEntity<HealthResponse> readiness() {
        if (healthService.databaseReady()) {
            return ResponseEntity.ok(new HealthResponse("ready", "backend"));
        }
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .body(new HealthResponse("unavailable", "backend"));
    }

    record HealthResponse(String status, String service) {}
}
