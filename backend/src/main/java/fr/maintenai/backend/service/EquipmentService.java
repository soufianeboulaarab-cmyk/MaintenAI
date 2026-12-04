package fr.maintenai.backend.service;

import fr.maintenai.backend.dto.EquipmentDtos.*;
import fr.maintenai.backend.entity.IndustrialSite;
import fr.maintenai.backend.entity.Machine;
import fr.maintenai.backend.repository.IndustrialSiteRepository;
import fr.maintenai.backend.repository.MachineRepository;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.domain.Sort;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.UUID;

@Service
public class EquipmentService {
    private final IndustrialSiteRepository sites;
    private final MachineRepository machines;

    public EquipmentService(IndustrialSiteRepository sites, MachineRepository machines) {
        this.sites = sites;
        this.machines = machines;
    }

    public List<SiteView> sites() {
        return sites.findAll(Sort.by("name", "id")).stream().map(SiteView::from).toList();
    }

    public SiteView createSite(SiteInput request) {
        return SiteView.from(sites.save(new IndustrialSite(request.name().strip(),
                request.location().strip(), request.description())));
    }

    @Transactional(readOnly = true)
    public List<MachineView> machines() {
        return machines.findAllByOrderByNameAscIdAsc().stream().map(MachineView::from).toList();
    }

    @Transactional(readOnly = true)
    public MachineView machine(UUID id) {
        return MachineView.from(findMachine(id));
    }

    @Transactional
    public MachineView createMachine(MachineInput request) {
        IndustrialSite site = findSite(request.siteId());
        return save(new Machine(site, request.serialNumber(), request.name(), request.type()), site, request);
    }

    @Transactional
    public MachineView updateMachine(UUID id, MachineInput request) {
        Machine machine = findMachine(id);
        return save(machine, findSite(request.siteId()), request);
    }

    private MachineView save(Machine machine, IndustrialSite site, MachineInput input) {
        machine.update(site, input.serialNumber().strip(), input.name().strip(), input.type().strip(),
                input.status(), input.description(), input.commissionedAt());
        try {
            return MachineView.from(machines.saveAndFlush(machine));
        } catch (DataIntegrityViolationException exception) {
            throw new EquipmentException(EquipmentException.Reason.CONFLICT, "Ce numéro de série est déjà utilisé.", exception);
        }
    }

    private IndustrialSite findSite(UUID id) {
        return sites.findById(id).orElseThrow(() -> new EquipmentException(EquipmentException.Reason.NOT_FOUND, "Site introuvable."));
    }

    private Machine findMachine(UUID id) {
        return machines.findById(id).orElseThrow(() -> new EquipmentException(EquipmentException.Reason.NOT_FOUND, "Machine introuvable."));
    }

}
