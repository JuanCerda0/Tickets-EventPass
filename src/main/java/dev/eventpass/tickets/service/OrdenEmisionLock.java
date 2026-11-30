package dev.eventpass.tickets.service;

import java.sql.PreparedStatement;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class OrdenEmisionLock {

    private final JdbcTemplate jdbcTemplate;
    private final boolean habilitado;

    @Autowired
    public OrdenEmisionLock(JdbcTemplate jdbcTemplate,
            @Value("${app.emision.advisory-lock:true}") boolean habilitado) {
        this.jdbcTemplate = jdbcTemplate;
        this.habilitado = habilitado;
    }

    public void bloquear(Long ordenId) {
        if (!habilitado) {
            return;
        }
        jdbcTemplate.execute((ConnectionCallback<Void>) connection -> {
            try (PreparedStatement statement = connection.prepareStatement(
                    "SELECT pg_advisory_xact_lock(?)")) {
                statement.setLong(1, ordenId);
                statement.execute();
            }
            return null;
        });
    }
}
