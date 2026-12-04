package fr.maintenai.backend.service;

public class EquipmentException extends RuntimeException {
    public enum Reason { NOT_FOUND, CONFLICT }

    private final Reason reason;

    EquipmentException(Reason reason, String message) {
        this(reason, message, null);
    }

    EquipmentException(Reason reason, String message, Throwable cause) {
        super(message, cause);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
