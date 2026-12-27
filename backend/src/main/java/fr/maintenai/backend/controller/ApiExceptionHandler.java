package fr.maintenai.backend.controller;

import fr.maintenai.backend.service.EquipmentException;
import fr.maintenai.backend.service.MonitoringException;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.NoHandlerFoundException;

@RestControllerAdvice
public class ApiExceptionHandler {
    @ExceptionHandler(NoHandlerFoundException.class)
    @ResponseStatus(HttpStatus.NOT_FOUND)
    ErrorResponse notFound() {
        return new ErrorResponse(new ErrorDetails("NOT_FOUND", "Route inconnue."));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    ErrorResponse invalidJson() {
        return new ErrorResponse(new ErrorDetails("INVALID_JSON", "JSON invalide."));
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    ErrorResponse invalidFields(MethodArgumentNotValidException exception) {
        var fields = exception.getBindingResult().getFieldErrors().stream()
                .map(error -> error.getField()).distinct().sorted().toList();
        return new ErrorResponse(new ErrorDetails("INVALID_FIELDS", "Champs invalides : " + String.join(", ", fields)));
    }

    @ExceptionHandler(EquipmentException.class)
    ResponseEntity<ErrorResponse> requestError(EquipmentException exception) {
        var status = switch (exception.reason()) {
            case NOT_FOUND -> HttpStatus.NOT_FOUND;
            case CONFLICT -> HttpStatus.CONFLICT;
        };
        return ResponseEntity.status(status).body(new ErrorResponse(
                new ErrorDetails("HTTP_" + status.value(), exception.getMessage())));
    }

    @ExceptionHandler(MonitoringException.class)
    ResponseEntity<ErrorResponse> monitoringError(MonitoringException exception) {
        var status = switch (exception.reason()) {
            case INVALID_INPUT -> HttpStatus.BAD_REQUEST;
            case NOT_FOUND -> HttpStatus.NOT_FOUND;
            case CONFLICT -> HttpStatus.CONFLICT;
            case UNAVAILABLE -> HttpStatus.SERVICE_UNAVAILABLE;
            case UPSTREAM_FAILURE -> HttpStatus.BAD_GATEWAY;
        };
        return ResponseEntity.status(status).body(new ErrorResponse(
                new ErrorDetails(exception.reason().name(), exception.getMessage())));
    }

    record ErrorResponse(ErrorDetails error) {}

    record ErrorDetails(String code, String message) {}
}
