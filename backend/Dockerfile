# syntax=docker/dockerfile:1
FROM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /app
COPY pom.xml .
COPY src ./src
RUN --mount=type=cache,id=maintenai-maven,target=/root/.m2/repository,sharing=locked \
    set -eu; \
    log=$(mktemp); \
    trap 'rm -f "$log"' EXIT; \
    for delay in 0 10 30; do \
        if [ "$delay" -gt 0 ]; then \
            printf 'Maven Central rate limited the build. Retrying in %s seconds.\n' "$delay"; \
            sleep "$delay"; \
        fi; \
        if mvn -B -U -DskipTests package >"$log" 2>&1; then \
            cat "$log"; \
            exit 0; \
        else \
            status=$?; \
        fi; \
        cat "$log"; \
        if ! grep -Eq 'status code: 429|Too Many Requests \(429\)' "$log"; then \
            exit "$status"; \
        fi; \
    done; \
    exit "$status"

FROM eclipse-temurin:21-jre-alpine
WORKDIR /app
COPY --from=build /app/target/maintenai-backend.jar ./app.jar
USER 10001:10001
EXPOSE 3000
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
