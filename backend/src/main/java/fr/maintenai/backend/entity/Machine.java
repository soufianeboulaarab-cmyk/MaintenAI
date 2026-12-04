package fr.maintenai.backend.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.annotations.SourceType;
import org.hibernate.type.SqlTypes;

import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "machine")
public class Machine {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "site_id", nullable = false)
    private IndustrialSite site;

    @Column(name = "serial_number", nullable = false, unique = true, columnDefinition = "text")
    private String serialNumber;

    @Column(nullable = false, columnDefinition = "text")
    private String name;

    @Column(nullable = false, columnDefinition = "text")
    private String type;

    @Enumerated(EnumType.STRING)
    @JdbcTypeCode(SqlTypes.NAMED_ENUM)
    @Column(nullable = false, columnDefinition = "\"MachineStatus\"")
    private MachineStatus status = MachineStatus.ACTIVE;

    @Column(columnDefinition = "text")
    private String description;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(nullable = false, columnDefinition = "jsonb")
    private String configuration = "{}";

    @Column(name = "commissioned_at", columnDefinition = "timestamptz(3)")
    private Instant commissionedAt;

    @CreationTimestamp(source = SourceType.DB)
    @Column(name = "created_at", nullable = false, updatable = false, columnDefinition = "timestamptz(3)")
    private Instant createdAt;

    protected Machine() {}

    public Machine(IndustrialSite site, String serialNumber, String name, String type) {
        this.site = site;
        this.serialNumber = serialNumber;
        this.name = name;
        this.type = type;
    }

    public void update(IndustrialSite site, String serialNumber, String name, String type,
                MachineStatus status, String description, Instant commissionedAt) {
        this.site = site;
        this.serialNumber = serialNumber;
        this.name = name;
        this.type = type;
        this.status = status;
        this.description = description;
        this.commissionedAt = commissionedAt;
    }

    public UUID getId() {
        return id;
    }

    public IndustrialSite getSite() {
        return site;
    }

    public String getSerialNumber() {
        return serialNumber;
    }

    public String getName() {
        return name;
    }

    public String getType() {
        return type;
    }

    public MachineStatus getStatus() {
        return status;
    }

    public void setStatus(MachineStatus status) {
        this.status = status;
    }

    public String getDescription() {
        return description;
    }

    public String getConfiguration() {
        return configuration;
    }

    public void setConfiguration(String configuration) {
        this.configuration = configuration;
    }

    public Instant getCommissionedAt() {
        return commissionedAt;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }
}
