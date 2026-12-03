package fr.maintenai.backend.equipment;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.domain.Sort;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@RestController
class EquipmentController {
    private final IndustrialSiteRepository sites;
    private final MachineRepository machines;

    EquipmentController(IndustrialSiteRepository sites, MachineRepository machines) {
        this.sites = sites;
        this.machines = machines;
    }

    @GetMapping("/api/sites")
    List<SiteView> sites() {
        return sites.findAll(Sort.by("name", "id")).stream().map(SiteView::from).toList();
    }

    @PostMapping("/api/sites")
    @ResponseStatus(HttpStatus.CREATED)
    SiteView createSite(@Valid @RequestBody SiteInput request) {
        return SiteView.from(sites.save(new IndustrialSite(request.name().strip(),
                request.location().strip(), request.description())));
    }

    @GetMapping("/api/machines")
    @Transactional(readOnly = true)
    List<MachineView> machines() {
        return machines.findAllByOrderByNameAscIdAsc().stream().map(MachineView::from).toList();
    }

    @GetMapping("/api/machines/{id}")
    @Transactional(readOnly = true)
    MachineView machine(@PathVariable UUID id) {
        return MachineView.from(findMachine(id));
    }

    @PostMapping("/api/machines")
    @ResponseStatus(HttpStatus.CREATED)
    @Transactional
    MachineView createMachine(@Valid @RequestBody MachineInput request) {
        IndustrialSite site = findSite(request.siteId());
        return save(new Machine(site, request.serialNumber(), request.name(), request.type()), site, request);
    }

    @PutMapping("/api/machines/{id}")
    @Transactional
    MachineView updateMachine(@PathVariable UUID id, @Valid @RequestBody MachineInput request) {
        Machine machine = findMachine(id);
        return save(machine, findSite(request.siteId()), request);
    }

    private MachineView save(Machine machine, IndustrialSite site, MachineInput input) {
        machine.update(site, input.serialNumber().strip(), input.name().strip(), input.type().strip(),
                input.status(), input.description(), input.commissionedAt());
        try {
            return MachineView.from(machines.saveAndFlush(machine));
        } catch (DataIntegrityViolationException exception) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Ce numéro de série est déjà utilisé.", exception);
        }
    }

    private IndustrialSite findSite(UUID id) {
        return sites.findById(id).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Site introuvable."));
    }

    private Machine findMachine(UUID id) {
        return machines.findById(id).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Machine introuvable."));
    }

    record SiteInput(@NotBlank @Size(max = 120) String name, @NotBlank @Size(max = 160) String location,
                     @Size(max = 2000) String description) {}

    record MachineInput(@NotNull UUID siteId, @NotBlank @Size(max = 120) String serialNumber,
                        @NotBlank @Size(max = 120) String name, @NotBlank @Size(max = 120) String type,
                        @NotNull MachineStatus status, @Size(max = 2000) String description, Instant commissionedAt) {}

    record SiteView(UUID id, String name, String location, String description) {
        static SiteView from(IndustrialSite site) {
            return new SiteView(site.getId(), site.getName(), site.getLocation(), site.getDescription());
        }
    }

    record MachineView(UUID id, UUID siteId, String siteName, String serialNumber, String name, String type,
                       MachineStatus status, String description, Instant commissionedAt, Instant createdAt) {
        static MachineView from(Machine machine) {
            return new MachineView(machine.getId(), machine.getSite().getId(), machine.getSite().getName(),
                    machine.getSerialNumber(), machine.getName(), machine.getType(), machine.getStatus(),
                    machine.getDescription(), machine.getCommissionedAt(), machine.getCreatedAt());
        }
    }
}
