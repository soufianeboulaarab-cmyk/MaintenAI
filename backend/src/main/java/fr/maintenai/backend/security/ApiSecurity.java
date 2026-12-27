package fr.maintenai.backend.security;

import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.web.SecurityFilterChain;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Configuration
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
class ApiSecurity {
    private static final Set<String> ROLES = Set.of(
            "SUPER_ADMIN", "INDUSTRIAL_ADMIN", "MAINTENANCE_MANAGER", "TECHNICIAN", "ANALYST");
    private static final String TELEMETRY_ROLE = "TELEMETRY_INGEST";
    private static final String[] EQUIPMENT = {"/api/sites", "/api/machines", "/api/machines/*"};

    @Bean
    SecurityFilterChain api(HttpSecurity http) throws Exception {
        return http
                .csrf(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(routes -> routes
                        .requestMatchers("/health", "/ready", "/api/health", "/api/ready", "/error").permitAll()
                        .requestMatchers(HttpMethod.GET, EQUIPMENT).hasAnyRole(ROLES.toArray(String[]::new))
                        .requestMatchers(EQUIPMENT).hasAnyRole("SUPER_ADMIN", "INDUSTRIAL_ADMIN")
                        .requestMatchers(HttpMethod.POST, "/api/measurements")
                            .hasAnyRole("SUPER_ADMIN", "INDUSTRIAL_ADMIN", TELEMETRY_ROLE)
                        .requestMatchers(HttpMethod.GET, "/api/machines/*/measurements",
                                "/api/machines/*/predictions", "/api/alerts", "/api/alerts/*", "/api/dashboard")
                            .hasAnyRole(ROLES.toArray(String[]::new))
                        .requestMatchers(HttpMethod.PATCH, "/api/alerts/*/acknowledge")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER")
                        .requestMatchers(HttpMethod.POST, "/api/interventions")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER")
                        .requestMatchers(HttpMethod.GET, "/api/technicians")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER")
                        .requestMatchers("/api/interventions", "/api/interventions/**")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER", "TECHNICIAN")
                        .requestMatchers(HttpMethod.GET, "/api/predictions/models", "/api/predictions/baseline",
                                "/api/simulations/pump/*")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER", "ANALYST")
                        .requestMatchers(HttpMethod.POST, "/api/predictions/run", "/api/simulations/machine-tool/anomaly",
                                "/api/simulations/*/pump", "/api/simulations/*/machine-tool")
                            .hasAnyRole("SUPER_ADMIN", "MAINTENANCE_MANAGER", "ANALYST")
                        .anyRequest().denyAll())
                .oauth2ResourceServer(resource -> resource.jwt(jwt -> jwt.jwtAuthenticationConverter(roles())))
                .build();
    }

    private JwtAuthenticationConverter roles() {
        var converter = new JwtAuthenticationConverter();
        converter.setJwtGrantedAuthoritiesConverter(jwt -> {
            Object access = jwt.getClaims().get("realm_access");
            if (!(access instanceof Map<?, ?> claims) || !(claims.get("roles") instanceof Collection<?> roles)) {
                return List.of();
            }
            return roles.stream()
                    .filter(role -> role instanceof String name && (ROLES.contains(name) || TELEMETRY_ROLE.equals(name)))
                    .<org.springframework.security.core.GrantedAuthority>map(role -> new SimpleGrantedAuthority("ROLE_" + role))
                    .toList();
        });
        return converter;
    }
}
