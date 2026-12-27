package fr.maintenai.backend.service;

public class MonitoringException extends RuntimeException {
    public enum Reason { INVALID_INPUT, NOT_FOUND, CONFLICT, UNAVAILABLE, UPSTREAM_FAILURE }

    private final Reason reason;

    MonitoringException(Reason reason, String message) {
        super(message);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
