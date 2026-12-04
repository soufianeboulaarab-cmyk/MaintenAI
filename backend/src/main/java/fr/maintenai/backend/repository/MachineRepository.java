package fr.maintenai.backend.repository;

import fr.maintenai.backend.entity.Machine;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.EntityGraph;
import java.util.List;

import java.util.UUID;

public interface MachineRepository extends JpaRepository<Machine, UUID> {
    @EntityGraph(attributePaths = "site")
    List<Machine> findAllByOrderByNameAscIdAsc();
}
