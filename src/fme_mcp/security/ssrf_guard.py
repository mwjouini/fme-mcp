"""SSRF Guard: Prevents Server-Side Request Forgery attacks."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from fme_mcp.core.config import settings
from fme_mcp.core.errors import SSRFError


class SSRFGuard:
    """Verifies URLs and resolves hostnames to disallow private and loopback networks."""

    def __init__(
        self,
        allowed_domains: list[str] | None = None,
        allow_private: bool | None = None,
    ) -> None:
        self.allowed_domains: list[str] = (
            allowed_domains if allowed_domains is not None else settings.allowed_outbound_domains
        )
        self.allow_private: bool = allow_private if allow_private is not None else False

    def _is_domain_allowed(self, hostname: str) -> bool:
        """Check whether hostname matches the configured domain allowlist."""
        if not self.allowed_domains or "*" in self.allowed_domains:
            return True

        host_norm = hostname.rstrip(".").lower()
        for entry in self.allowed_domains:
            domain = entry.strip().rstrip(".").lower()
            if not domain:
                continue
            if domain.startswith("*."):
                suffix = domain[1:]  # ".example.com"
                if host_norm.endswith(suffix):
                    return True
            elif host_norm == domain or host_norm.endswith(f".{domain}"):
                return True
        return False

    @staticmethod
    def _is_ip_blocked(
        ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
        *,
        allow_private: bool,
    ) -> bool:
        """Evaluate whether a parsed IP (and any IPv4-mapped address) is forbidden."""
        candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip_obj]
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            candidates.append(ip_obj.ipv4_mapped)

        for addr in candidates:
            # Always block metadata/link-local, multicast, and unspecified addresses
            if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
                return True
            if not allow_private and (
                not addr.is_global or addr.is_private or addr.is_loopback or addr.is_reserved
            ):
                return True
        return False

    def validate_url(
        self,
        url: str,
        *,
        allow_private: bool | None = None,
        require_https_if_auth: bool = False,
        has_auth: bool = False,
    ) -> str:
        """Validate an outbound URL.

        Args:
            url: URL string to inspect.
            allow_private: Override instance setting for private/loopback network access.
            require_https_if_auth: Require HTTPS when credentials are sent.
            has_auth: Whether the outbound request carries authentication credentials.

        Returns:
            Validated URL string.

        Raises:
            SSRFError: If the target violates scheme, credential, allowlist, or IP rules.
        """
        if not url or any(ch in url for ch in ("\0", "\r", "\n")):
            raise SSRFError("Target URL is empty or contains illegal control characters")

        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("http", "https"):
            raise SSRFError(f"Unsupported URL scheme: {parsed.scheme}. Only HTTP/HTTPS permitted.")

        if require_https_if_auth and has_auth and scheme != "https":
            raise SSRFError("HTTPS is required for authenticated outbound requests.")

        if parsed.username is not None or parsed.password is not None:
            raise SSRFError("URLs with embedded userinfo credentials are not permitted.")

        hostname = parsed.hostname
        if not hostname:
            raise SSRFError("Target URL missing valid hostname")

        try:
            _ = parsed.port
        except ValueError as e:
            raise SSRFError("Target URL contains invalid port") from e

        effective_allow_private = self.allow_private if allow_private is None else allow_private

        # Resolve IP addresses for hostname before checking domain allowlist so loopback/metadata
        # IPs always fail with SSRFError cleanly.
        try:
            addr_info = socket.getaddrinfo(hostname, None)
        except socket.gaierror as e:
            raise SSRFError(f"Failed to resolve hostname '{hostname}'") from e

        for item in addr_info:
            ip_raw = str(item[4][0]).split("%", 1)[0]
            try:
                ip_obj = ipaddress.ip_address(ip_raw)
            except ValueError as e:
                raise SSRFError("Resolved target address is invalid") from e

            if self._is_ip_blocked(ip_obj, allow_private=effective_allow_private):
                raise SSRFError(
                    f"Outbound connection to '{hostname}' blocked: target address is not permitted."
                )

        if not self._is_domain_allowed(hostname):
            raise SSRFError(
                f"Outbound connection to '{hostname}' blocked: domain is not in allowlist."
            )

        return url


ssrf_guard = SSRFGuard()
