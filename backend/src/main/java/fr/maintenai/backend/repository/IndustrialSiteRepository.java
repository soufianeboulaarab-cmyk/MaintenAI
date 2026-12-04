package fr.maintenai.backend.repository;

import fr.maintenai.backend.entity.IndustrialSite;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.UUID;

public interface IndustrialSiteRepository extends JpaRepository<IndustrialSite, UUID> {}
