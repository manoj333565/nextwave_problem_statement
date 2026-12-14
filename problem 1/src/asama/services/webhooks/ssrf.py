"""SSRF egress protection validating webhook URLs and resolved IP addresses."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlparse

from asama.config import get_settings


class SSRFBlockedError(ValueError):
    """Raised when a webhook URL violates scheme or IP egress rules."""


def _is_blocked_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_webhook_url(
    url: str,
    *,
    allow_http: bool | None = None,
    allow_private_ips: bool | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> str:
    """Validate webhook URL scheme, hostname, and resolved IP addresses against SSRF."""
    settings = get_settings()
    http_allowed = settings.allow_insecure_http_webhooks if allow_http is None else allow_http
    private_allowed = settings.allow_private_webhook_ips if allow_private_ips is None else allow_private_ips

    parsed = urlparse(url)
    allowed_schemes = ("https", "http") if http_allowed else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        raise SSRFBlockedError(f"Disallowed webhook URL scheme: {parsed.scheme!r}")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError("Webhook URL missing hostname")

    if private_allowed:
        return url

    # Direct IP literal check
    try:
        ipaddress.ip_address(hostname)
        ips = [hostname]
    except ValueError:
        if resolver is not None:
            ips = resolver(hostname)
        else:
            try:
                infos = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
                ips = [info[4][0] for info in infos]
            except socket.gaierror as exc:
                raise SSRFBlockedError(f"Unable to resolve webhook hostname: {hostname}") from exc

    if not ips:
        raise SSRFBlockedError(f"No IP addresses resolved for webhook hostname: {hostname}")

    for ip_str in ips:
        if _is_blocked_ip(ip_str):
            raise SSRFBlockedError(
                f"Webhook target {hostname} resolved to blocked internal/reserved IP {ip_str}"
            )

    return url
