package fr.maintenai.backend.controller;

import fr.maintenai.backend.dto.EquipmentDtos.*;
import fr.maintenai.backend.service.EquipmentService;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.UUID;

@RestController
class EquipmentController {
    private final EquipmentService equipment;

    EquipmentController(EquipmentService equipment) {
        this.equipment = equipment;
    }

    @GetMapping("/api/sites")
    List<SiteView> sites() {
        return equipment.sites();
    }

    @PostMapping("/api/sites")
    @ResponseStatus(HttpStatus.CREATED)
    SiteView createSite(@Valid @RequestBody SiteInput request) {
        return equipment.createSite(request);
    }

    @GetMapping("/api/machines")
    List<MachineView> machines() {
        return equipment.machines();
    }

    @GetMapping("/api/machines/{id}")
    MachineView machine(@PathVariable UUID id) {
        return equipment.machine(id);
    }

    @PostMapping("/api/machines")
    @ResponseStatus(HttpStatus.CREATED)
    MachineView createMachine(@Valid @RequestBody MachineInput request) {
        return equipment.createMachine(request);
    }

    @PutMapping("/api/machines/{id}")
    MachineView updateMachine(@PathVariable UUID id, @Valid @RequestBody MachineInput request) {
        return equipment.updateMachine(id, request);
    }
}
