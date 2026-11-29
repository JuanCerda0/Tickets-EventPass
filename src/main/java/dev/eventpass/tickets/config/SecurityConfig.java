package dev.eventpass.tickets.config;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;

import dev.eventpass.tickets.service.JwtTokenService;

@Configuration
public class SecurityConfig {

    private final JwtTokenService jwtTokenService;
    private final JsonAuthenticationEntryPoint authenticationEntryPoint;
    private final JsonAccessDeniedHandler accessDeniedHandler;
    private final String serviceKey;

    @Autowired
    public SecurityConfig(
        JwtTokenService jwtTokenService,
        JsonAuthenticationEntryPoint authenticationEntryPoint,
        JsonAccessDeniedHandler accessDeniedHandler,
        @Value("${app.internal.service-key:}") String serviceKey
    ) {
        this.jwtTokenService = jwtTokenService;
        this.authenticationEntryPoint = authenticationEntryPoint;
        this.accessDeniedHandler = accessDeniedHandler;
        this.serviceKey = serviceKey;
    }

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        return http
            .csrf(AbstractHttpConfigurer::disable)
            .formLogin(AbstractHttpConfigurer::disable)
            .httpBasic(AbstractHttpConfigurer::disable)
            .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .authorizeHttpRequests(authorize -> authorize
                .requestMatchers(HttpMethod.POST, "/api/v1/interno/emisiones").hasRole("SERVICIO")
                .requestMatchers(HttpMethod.POST, "/api/v1/interno/tickets", "/interno/tickets")
                    .hasRole("COMPRADOR")
                .requestMatchers(HttpMethod.GET, "/api/v1/tickets/mis-tickets").hasRole("COMPRADOR")
                .requestMatchers(HttpMethod.POST, "/api/v1/tickets/*/validaciones").hasRole("STAFF")
                .anyRequest().denyAll()
            )
            .exceptionHandling(exceptions -> exceptions
                .authenticationEntryPoint(authenticationEntryPoint)
                .accessDeniedHandler(accessDeniedHandler)
            )
            .addFilterBefore(new JwtAuthenticationFilter(jwtTokenService), UsernamePasswordAuthenticationFilter.class)
            .addFilterBefore(
                new ServiceKeyAuthenticationFilter(serviceKey, authenticationEntryPoint),
                UsernamePasswordAuthenticationFilter.class
            )
            .build();
    }
}
