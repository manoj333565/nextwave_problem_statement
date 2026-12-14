"""Unit tests for Pydantic hardware and agent schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas import (
    AnswerPayload,
    AvailabilityStatus,
    ConfidenceLevel,
    CPUInfo,
    EvidenceRecord,
    GPUDevice,
    GPUInfo,
    HardwareDomain,
    HardwareSnapshot,
    MemoryInfo,
    MemoryModule,
    MotherboardBIOSInfo,
    PermissionStatus,
    SlotSummary,
    StorageDevice,
    StorageInfo,
    SystemInfo,
)


@pytest.mark.unit
def test_schema_defaults_and_snapshot_evidence_aggregation() -> None:
    cpu_ev = EvidenceRecord(
        field_name="cpu.model",
        value_summary="Core i7-1360P",
        source="lscpu -J",
        availability=AvailabilityStatus.AVAILABLE,
        permission=PermissionStatus.GRANTED,
        confidence=ConfidenceLevel.CONFIRMED,
    )
    mem_ev = EvidenceRecord(
        field_name="memory.slots",
        value_summary=None,
        source="dmidecode -t memory",
        availability=AvailabilityStatus.PERMISSION_DENIED,
        permission=PermissionStatus.DENIED,
        confidence=ConfidenceLevel.UNVERIFIED,
    )
    snapshot = HardwareSnapshot(
        cpu=CPUInfo(model="Core i7-1360P", physical_cores=12, logical_cores=16, evidence=[cpu_ev]),
        memory=MemoryInfo(
            total_gb=15.68,
            modules=[MemoryModule(slot_locator="DIMM0", size_gb=16.0, memory_type="DDR5")],
            slot_summary=SlotSummary(slots_total=2, slots_used=1, slots_free=1, max_capacity_gb=64),
            evidence=[mem_ev],
        ),
        storage=StorageInfo(devices=[StorageDevice(name="nvme0n1", transport="nvme")]),
        gpu=GPUInfo(devices=[GPUDevice(manufacturer="Intel", gpu_class="integrated")]),
        motherboard=MotherboardBIOSInfo(manufacturer="LENOVO"),
        system=SystemInfo(distro_name="Ubuntu"),
    )

    assert snapshot.get_domain(HardwareDomain.CPU) is snapshot.cpu
    all_ev = snapshot.all_evidence()
    assert len(all_ev) == 2
    assert all_ev[1].availability == AvailabilityStatus.PERMISSION_DENIED

    payload = AnswerPayload(
        answer_text="Verified 15.68 GiB RAM.",
        domains_used=[HardwareDomain.MEMORY],
        confirmed_facts=["15.68 GiB installed"],
        evidence=[mem_ev],
    )
    assert payload.domains_used == [HardwareDomain.MEMORY]


@pytest.mark.unit
def test_schema_validation_rejects_invalid_numbers() -> None:
    with pytest.raises(ValidationError):
        CPUInfo(physical_cores=0)

    with pytest.raises(ValidationError):
        MemoryInfo(utilization_percent=120.0)

    with pytest.raises(ValidationError):
        GPUDevice(vram_mb=0)
