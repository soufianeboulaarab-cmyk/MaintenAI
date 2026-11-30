package fr.maintenai.backend.health;

import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
class HealthController {
    private final JdbcTemplate database;

    HealthController(JdbcTemplate database) {
        this.database = database;
    }

    @GetMapping({"/health", "/api/health"})
    HealthResponse health() {
        return new HealthResponse("ok", "backend");
    }

    @GetMapping({"/ready", "/api/ready"})
    ResponseEntity<HealthResponse> readiness() {
        try {
            database.queryForObject("SELECT 1", Integer.class);
            return ResponseEntity.ok(new HealthResponse("ready", "backend"));
        } catch (DataAccessException exception) {
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                    .body(new HealthResponse("unavailable", "backend"));
        }
    }

    record HealthResponse(String status, String service) {}
}
