"""Privacy filtering service for hardware snapshots prior to LLM serialization."""

from __future__ import annotations

import json
from typing import Any

from app.schemas.agent import HardwareSnapshot
from app.schemas.common import HardwareDomain
from app.security.sanitizer import frame_untrusted_hardware_data, redact_hardware_text


class PrivacyService:
    """Serializes and redacts hardware evidence before sending to an LLM provider."""

    def __init__(self, *, strict_privacy: bool = True) -> None:
        self._strict_privacy = strict_privacy

    def serialize_snapshot(
        self,
        snapshot: HardwareSnapshot,
        *,
        domains: list[HardwareDomain] | None = None,
        apply_redaction: bool = True,
    ) -> str:
        """Serialize selected domains into sanitized, untrusted-fenced JSON."""
        target_domains = list(HardwareDomain) if domains is None else domains
        payload: dict[str, Any] = {}
        hostname = snapshot.system.hostname if snapshot.system else None

        for domain in target_domains:
            model = snapshot.get_domain(domain)
            if model is not None:
                payload[domain.value] = model.model_dump(mode="json")

        raw_json = json.dumps(payload, indent=2, ensure_ascii=True)
        if apply_redaction and self._strict_privacy:
            raw_json = redact_hardware_text(
                raw_json,
                strict_privacy=True,
                hostname=hostname,
            )
            if snapshot.system and snapshot.system.hostname:
                # Ensure JSON field value for hostname itself is also masked
                raw_json = raw_json.replace(
                    f'"hostname": "{snapshot.system.hostname}"',
                    '"hostname": "[REDACTED_HOST]"',
                )

        return frame_untrusted_hardware_data(raw_json)
