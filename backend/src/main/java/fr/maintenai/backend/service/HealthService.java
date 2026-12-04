package fr.maintenai.backend.service;

import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

@Service
public class HealthService {
    private final JdbcTemplate database;

    public HealthService(JdbcTemplate database) {
        this.database = database;
    }

    public boolean databaseReady() {
        try {
            database.queryForObject("SELECT 1", Integer.class);
            return true;
        } catch (DataAccessException exception) {
            return false;
        }
    }
}
