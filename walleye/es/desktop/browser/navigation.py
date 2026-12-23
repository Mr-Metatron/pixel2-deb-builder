"""Resolve the address typed into the browser without sending it to a search service."""
from ipaddress import ip_address
from urllib.parse import urlsplit

HOME = "http://127.0.0.1:9091/pixel2-settings"


def home_uri(value):
    address = (value or "").strip()
    if any(char.isspace() or ord(char) < 32 for char in address):
        return HOME
    try:
        parts = urlsplit(address)
        if parts.scheme in ("http", "https") and parts.hostname:
            _ = parts.port  # Validate the optional port.
            return address
    except ValueError:
        return HOME
    return HOME


def address_uri(text):
    address = text.strip()
    if not address:
        raise ValueError("Enter a web address")
    parsed = urlsplit(address)
    if (parsed.scheme and parsed.netloc) or parsed.scheme in {"about", "data", "file"}:
        return address
    parts = urlsplit("//" + address)
    host = parts.hostname
    if not host or any(c.isspace() for c in host):
        raise ValueError("Enter a valid host name")
    # Reading port also validates its range and catches unbracketed IPv6.
    _ = parts.port
    try:
        ip = ip_address(host)
    except ValueError:
        local = "." not in host or host.rstrip(".").endswith((".local", ".localhost"))
    else:
        local = ip.is_private or ip.is_link_local
    return ("http://" if local else "https://") + address
