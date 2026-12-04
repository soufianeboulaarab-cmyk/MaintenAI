package fr.maintenai.backend.dto;

import fr.maintenai.backend.entity.IndustrialSite;
import fr.maintenai.backend.entity.Machine;
import fr.maintenai.backend.entity.MachineStatus;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.time.Instant;
import java.util.UUID;

public final class EquipmentDtos {
    private EquipmentDtos() {}

    public record SiteInput(@NotBlank @Size(max = 120) String name, @NotBlank @Size(max = 160) String location,
                     @Size(max = 2000) String description) {}

    public record MachineInput(@NotNull UUID siteId, @NotBlank @Size(max = 120) String serialNumber,
                        @NotBlank @Size(max = 120) String name, @NotBlank @Size(max = 120) String type,
                        @NotNull MachineStatus status, @Size(max = 2000) String description, Instant commissionedAt) {}

    public record SiteView(UUID id, String name, String location, String description) {
        public static SiteView from(IndustrialSite site) {
            return new SiteView(site.getId(), site.getName(), site.getLocation(), site.getDescription());
        }
    }

    public record MachineView(UUID id, UUID siteId, String siteName, String serialNumber, String name, String type,
                       MachineStatus status, String description, Instant commissionedAt, Instant createdAt) {
        public static MachineView from(Machine machine) {
            return new MachineView(machine.getId(), machine.getSite().getId(), machine.getSite().getName(),
                    machine.getSerialNumber(), machine.getName(), machine.getType(), machine.getStatus(),
                    machine.getDescription(), machine.getCommissionedAt(), machine.getCreatedAt());
        }
    }
}
