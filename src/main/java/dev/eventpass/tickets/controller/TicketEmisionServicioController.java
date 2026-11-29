package dev.eventpass.tickets.controller;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import dev.eventpass.tickets.dto.request.EmitirTicketsRequest;
import dev.eventpass.tickets.dto.response.EmitirTicketsResponse;
import dev.eventpass.tickets.service.ResultadoEmision;
import dev.eventpass.tickets.service.TicketService;
import jakarta.validation.Valid;

@RestController
@RequestMapping("/api/v1/interno/emisiones")
public class TicketEmisionServicioController {

    private final TicketService ticketService;

    @Autowired
    public TicketEmisionServicioController(TicketService ticketService) {
        this.ticketService = ticketService;
    }

    @PostMapping
    public ResponseEntity<EmitirTicketsResponse> emitir(@Valid @RequestBody EmitirTicketsRequest request) {
        ResultadoEmision resultado = ticketService.emitirDesdeServicio(request);
        HttpStatus status = resultado.creada() ? HttpStatus.CREATED : HttpStatus.OK;
        return ResponseEntity.status(status).body(resultado.respuesta());
    }
}
