"""SSRF Security module for web search and fetching tools.

Guarantees perimeter security by validating URLs and blocking:
- Non-HTTP/HTTPS schemes (file://, ftp://, gopher://, etc.)
- Loopback addresses (127.0.0.1, localhost, ::1, 0.0.0.0)
- Private IP ranges (RFC 1918: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, fc00::/7)
- Link-local addresses (169.254.0.0/16, fe80::/10)
- Reserved, multicast, and unspecified addresses
- Internal and local domains (*.local, *.internal, *.lan, etc.)
- DNS rebinding to internal addresses
"""

import ipaddress
import logging
import socket
import urllib.parse
from typing import Tuple

logger = logging.getLogger("cecioclaw.tools.web_search.security")


class SSRFSecurityError(Exception):
    """Exception raised when a URL fails SSRF safety validation."""
    pass


FORBIDDEN_DOMAIN_SUFFIXES = (
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".localdomain",
    ".corp",
    ".localhost",
)

FORBIDDEN_HOSTNAMES = {
    "localhost",
    "ip6-localhost",
    "ip6-loopback",
    "0.0.0.0",
}


def _is_ip_forbidden(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> Tuple[bool, str]:
    """Check if an IPv4 or IPv6 address is prohibited by SSRF security rules."""
    # Handle IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped

    if ip.is_loopback:
        return True, f"L'indirizzo IP '{ip}' è un indirizzo di loopback locale."
    if ip.is_private:
        return True, f"L'indirizzo IP '{ip}' fa parte di una subnet privata (RFC 1918 / RFC 4193)."
    if ip.is_link_local:
        return True, f"L'indirizzo IP '{ip}' è un indirizzo link-local riservato."
    if ip.is_reserved:
        return True, f"L'indirizzo IP '{ip}' è riservato dall'IANA."
    if ip.is_multicast:
        return True, f"L'indirizzo IP '{ip}' è un indirizzo multicast."
    if ip.is_unspecified:
        return True, f"L'indirizzo IP '{ip}' è non specificato (0.0.0.0 / ::)."

    return False, ""


def is_safe_url(url: str) -> Tuple[bool, str]:
    """Validate that the given URL is safe to fetch and not an SSRF attempt.
    
    Args:
        url: The candidate URL string.
        
    Returns:
        Tuple of (is_safe: bool, reason: str). If safe, reason is empty string.
    """
    if not url or not isinstance(url, str) or not url.strip():
        return False, "URL vuoto o non valido."

    url = url.strip()

    try:
        parsed = urllib.parse.urlsplit(url)
    except Exception as e:
        return False, f"Impossibile analizzare l'URL: {e}"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"Schema non consentito: '{scheme}'. Sono ammessi esclusivamente http e https."

    hostname = parsed.hostname
    if not hostname:
        return False, "Hostname mancante nell'URL."

    hostname = hostname.rstrip(".").lower()

    if hostname in FORBIDDEN_HOSTNAMES:
        return False, f"Accesso bloccato: l'hostname '{hostname}' è riservato o locale."

    for suffix in FORBIDDEN_DOMAIN_SUFFIXES:
        if hostname.endswith(suffix):
            return False, f"Accesso bloccato: il dominio '{hostname}' appartiene a una rete locale/interna ({suffix})."

    # Check if hostname is an explicit IP address
    try:
        ip_obj = ipaddress.ip_address(hostname)
        forbidden, reason = _is_ip_forbidden(ip_obj)
        if forbidden:
            return False, f"Accesso bloccato: {reason}"
        return True, ""
    except ValueError:
        # Not a raw IP literal, proceed to DNS resolution
        pass

    # Resolve domain to IP addresses via DNS
    try:
        # socket.getaddrinfo returns a list of 5-tuples: (family, type, proto, canonname, sockaddr)
        # sockaddr is (address, port) for AF_INET and (address, port, flowinfo, scope_id) for AF_INET6
        addr_info = socket.getaddrinfo(hostname, None)
        if not addr_info:
            return False, f"Risoluzione DNS fallita per '{hostname}': nessun indirizzo trovato."

        resolved_ips = set()
        for entry in addr_info:
            sockaddr = entry[4]
            if sockaddr and len(sockaddr) > 0:
                resolved_ips.add(sockaddr[0])

        for ip_str in resolved_ips:
            try:
                ip_obj = ipaddress.ip_address(ip_str)
                forbidden, reason = _is_ip_forbidden(ip_obj)
                if forbidden:
                    return False, (
                        f"Accesso bloccato: il dominio '{hostname}' si risolve sull'IP non consentito '{ip_str}' "
                        f"({reason})."
                    )
            except ValueError:
                return False, f"Indirizzo IP risolto non valido: '{ip_str}'."

    except socket.gaierror as e:
        logger.warning(f"DNS lookup failed for {hostname}: {e}")
        return False, f"Risoluzione DNS fallita per '{hostname}': {e}"
    except Exception as e:
        logger.warning(f"Error resolving {hostname}: {e}")
        return False, f"Errore durante la risoluzione di sicurezza per '{hostname}': {e}"

    return True, ""


def validate_url_safety(url: str) -> str:
    """Validate that the URL is safe, raising SSRFSecurityError if unsafe.
    
    Args:
        url: The candidate URL string.
        
    Returns:
        The validated URL string.
        
    Raises:
        SSRFSecurityError: If the URL violates SSRF safety rules.
    """
    is_safe, reason = is_safe_url(url)
    if not is_safe:
        raise SSRFSecurityError(reason)
    return url
