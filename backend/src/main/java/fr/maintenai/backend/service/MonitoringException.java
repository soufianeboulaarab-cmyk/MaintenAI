package fr.maintenai.backend.service;

public class MonitoringException extends RuntimeException {
    public enum Reason { NOT_FOUND, CONFLICT, UNAVAILABLE, UPSTREAM_FAILURE }

    private final Reason reason;

    MonitoringException(Reason reason, String message) {
        super(message);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
