package dev.eventpass.tickets;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Instant;
import java.util.Base64;
import java.util.Date;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import tools.jackson.databind.ObjectMapper;

@SpringBootTest(properties = {
    "spring.datasource.url=jdbc:h2:mem:tickets_test;DB_CLOSE_DELAY=-1;MODE=PostgreSQL",
    "spring.datasource.driver-class-name=org.h2.Driver",
    "spring.datasource.username=sa",
    "spring.datasource.password=",
    "spring.jpa.hibernate.ddl-auto=create-drop",
    "app.jwt.secret-base64=MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
    "app.internal.service-key=eventpass-service-test-key-32-chars",
    "app.emision.advisory-lock=false"
})
@AutoConfigureMockMvc
class TicketsApplicationTests {

    private static final String CLAVE_PRUEBA = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Test
    void emiteConsultaYValidaSinLevantarUsersNiOrdenes() throws Exception {
        String comprador = token(12, "COMPRADOR");
        String staff = token(21, "STAFF");
        String solicitud = """
            {"ordenId":901,"usuarioId":12,"eventoId":45,"cantidad":1}
            """;

        String respuestaEmision = mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("X-EventPass-Service-Key", "eventpass-service-test-key-32-chars")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isCreated())
            .andReturn().getResponse().getContentAsString();
        String codigo = objectMapper.readTree(respuestaEmision)
            .path("tickets").path(0).path("codigo").asString();

        String respuestaReintento = mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("X-EventPass-Service-Key", "eventpass-service-test-key-32-chars")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        assertEquals(codigo, objectMapper.readTree(respuestaReintento)
            .path("tickets").path(0).path("codigo").asString());

        String respuestaConsulta = mockMvc.perform(get("/api/v1/tickets/mis-tickets")
                .queryParam("usuarioId", "12")
                .header("Authorization", "Bearer " + comprador))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        assertEquals(codigo, objectMapper.readTree(respuestaConsulta).path(0).path("codigo").asString());

        mockMvc.perform(post("/api/v1/tickets/{codigo}/validaciones", codigo)
                .header("Authorization", "Bearer " + staff))
            .andExpect(status().isOk());
        mockMvc.perform(post("/api/v1/tickets/{codigo}/validaciones", codigo)
                .header("Authorization", "Bearer " + staff))
            .andExpect(status().isConflict());
        mockMvc.perform(get("/api/v1/tickets/mis-tickets")
                .queryParam("usuarioId", "12"))
            .andExpect(status().isUnauthorized());
    }

    @Test
    void emisionDeServicioExigeClaveYConservaIdempotencia() throws Exception {
        String solicitud = """
            {"ordenId":902,"usuarioId":12,"eventoId":45,"cantidad":1}
            """;

        mockMvc.perform(post("/api/v1/interno/emisiones")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isUnauthorized());
        mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("X-EventPass-Service-Key", "clave-incorrecta")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isUnauthorized());
        mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("Authorization", "Bearer " + token(12, "COMPRADOR"))
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isUnauthorized());

        String primeraRespuesta = mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("X-EventPass-Service-Key", "eventpass-service-test-key-32-chars")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isCreated())
            .andReturn().getResponse().getContentAsString();
        String reintento = mockMvc.perform(post("/api/v1/interno/emisiones")
                .header("X-EventPass-Service-Key", "eventpass-service-test-key-32-chars")
                .contentType(MediaType.APPLICATION_JSON)
                .content(solicitud))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        assertEquals(primeraRespuesta, reintento);

        for (String ruta : new String[]{"/api/v1/interno/tickets", "/interno/tickets"}) {
            mockMvc.perform(post(ruta)
                    .header("Authorization", "Bearer " + token(12, "COMPRADOR"))
                    .contentType(MediaType.APPLICATION_JSON)
                    .content(solicitud))
                .andExpect(status().isForbidden());
        }
    }

    private String token(long usuarioId, String rol) {
        Instant ahora = Instant.now();
        return Jwts.builder()
            .issuer("eventpass-users")
            .subject(Long.toString(usuarioId))
            .claim("email", "test@example.com")
            .claim("rol", rol)
            .issuedAt(Date.from(ahora))
            .expiration(Date.from(ahora.plusSeconds(3600)))
            .signWith(Keys.hmacShaKeyFor(Base64.getDecoder().decode(CLAVE_PRUEBA)))
            .compact();
    }
}
