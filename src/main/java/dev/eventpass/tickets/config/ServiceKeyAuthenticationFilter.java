package dev.eventpass.tickets.config;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;

import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

public class ServiceKeyAuthenticationFilter extends OncePerRequestFilter {

    private static final String PATH = "/api/v1/interno/emisiones";
    private static final String HEADER = "X-EventPass-Service-Key";

    private final byte[] expectedKey;
    private final JsonAuthenticationEntryPoint authenticationEntryPoint;

    public ServiceKeyAuthenticationFilter(String serviceKey, JsonAuthenticationEntryPoint authenticationEntryPoint) {
        if (!serviceKey.isBlank() && serviceKey.length() < 32) {
            throw new IllegalArgumentException("INTERNAL_SERVICE_KEY debe tener al menos 32 caracteres");
        }
        this.expectedKey = serviceKey.getBytes(StandardCharsets.UTF_8);
        this.authenticationEntryPoint = authenticationEntryPoint;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !"POST".equals(request.getMethod())
            || !(request.getContextPath() + PATH).equals(request.getRequestURI());
    }

    @Override
    protected void doFilterInternal(
        HttpServletRequest request,
        HttpServletResponse response,
        FilterChain filterChain
    ) throws ServletException, IOException {
        String suppliedKey = request.getHeader(HEADER);
        if (expectedKey.length == 0 || suppliedKey == null || !MessageDigest.isEqual(
            expectedKey, suppliedKey.getBytes(StandardCharsets.UTF_8)
        )) {
            SecurityContextHolder.clearContext();
            authenticationEntryPoint.commence(
                request, response, new BadCredentialsException("Credencial de servicio inválida")
            );
            return;
        }

        var authentication = new UsernamePasswordAuthenticationToken(
            "lambda-emision", null, List.of(new SimpleGrantedAuthority("ROLE_SERVICIO"))
        );
        SecurityContextHolder.getContext().setAuthentication(authentication);
        filterChain.doFilter(request, response);
    }
}
