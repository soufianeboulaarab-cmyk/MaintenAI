package fr.maintenai.backend.web;

import org.springframework.http.HttpStatus;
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

    record ErrorResponse(ErrorDetails error) {}

    record ErrorDetails(String code, String message) {}
}
