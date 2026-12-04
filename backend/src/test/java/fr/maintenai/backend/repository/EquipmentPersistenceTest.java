package fr.maintenai.backend.repository;

import fr.maintenai.backend.entity.IndustrialSite;
import fr.maintenai.backend.entity.Machine;
import fr.maintenai.backend.entity.MachineStatus;

import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

import static org.assertj.core.api.Assertions.assertThat;

@EnabledIfEnvironmentVariable(named = "MAINTENAI_POSTGRES_TEST", matches = "true")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@Transactional
class EquipmentPersistenceTest {
    @Autowired
    private IndustrialSiteRepository sites;

    @Autowired
    private MachineRepository machines;

    @Autowired
    private EntityManager entityManager;

    @Test
    void storesAndReloadsEquipmentUsingTheExistingPostgresTypes() {
        IndustrialSite site = sites.save(new IndustrialSite("Atelier", "Casablanca", null));
        Machine machine = machines.saveAndFlush(new Machine(site, "TEST-001", "Pompe", "Hydraulique"));
        entityManager.clear();

        Machine storedMachine = machines.findById(machine.getId()).orElseThrow();
        assertThat(storedMachine.getSite().getName()).isEqualTo("Atelier");
        assertThat(storedMachine.getStatus()).isEqualTo(MachineStatus.ACTIVE);
        assertThat(storedMachine.getConfiguration()).isEqualTo("{}");
        assertThat(storedMachine.getCreatedAt()).isNotNull();

        storedMachine.setStatus(MachineStatus.MAINTENANCE);
        storedMachine.setConfiguration("[1,2]");
        entityManager.flush();
        entityManager.clear();

        Machine updatedMachine = machines.findById(machine.getId()).orElseThrow();
        assertThat(updatedMachine.getStatus()).isEqualTo(MachineStatus.MAINTENANCE);
        assertThat(updatedMachine.getConfiguration()).isEqualTo("[1, 2]");
    }
}
