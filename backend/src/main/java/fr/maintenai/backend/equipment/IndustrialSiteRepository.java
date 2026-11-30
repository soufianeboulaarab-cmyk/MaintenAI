package fr.maintenai.backend.equipment;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.UUID;

public interface IndustrialSiteRepository extends JpaRepository<IndustrialSite, UUID> {}
