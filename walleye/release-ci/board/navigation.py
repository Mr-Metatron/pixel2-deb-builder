# SPDX-License-Identifier: GPL-3.0-only
"""Interpret the address bar and command line without starting a display."""
import argparse
from ipaddress import ip_address
from urllib.parse import urlsplit

HOME = "about:blank"
APP_ID = "org.example.TouchBrowser"


def home_uri(value):
    if not value:
        return HOME
    if value == HOME:
        return value
    if any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Home must be about:blank or an HTTP(S) URL")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Home must be about:blank or an HTTP(S) URL")
    _ = parts.port
    return value


def address_uri(text):
    address = text.strip()
    if not address:
        raise ValueError("Enter a web address")
    parsed = urlsplit(address)
    if parsed.scheme in {"about", "data", "file"}:
        return address
    if parsed.scheme and address[len(parsed.scheme):].startswith("://"):
        # Validate explicit authorities as well as the host:port shorthand.
        if not parsed.hostname or any(c.isspace() for c in parsed.netloc):
            raise ValueError("Enter a valid host name")
        _ = parsed.port
        return address
    parts = urlsplit("//" + address)
    host = parts.hostname
    if not host or any(c.isspace() for c in host):
        raise ValueError("Enter a valid host name")
    _ = parts.port
    try:
        ip = ip_address(host)
    except ValueError:
        local = "." not in host or host.rstrip(".").endswith((".local", ".localhost"))
    else:
        local = ip.is_private or ip.is_link_local
    return ("http://" if local else "https://") + address


def parse_launch(argv, environ):
    parser = argparse.ArgumentParser(description="Open a single-bar GTK touch browser.")
    parser.add_argument("--home", default=environ.get("TOUCH_BROWSER_HOME"),
                        help="Home button target (default: about:blank)")
    parser.add_argument("--app-id", default=environ.get("TOUCH_BROWSER_APP_ID", APP_ID),
                        help="D-Bus application ID for this instance")
    parser.add_argument("address", nargs="?", help="Address to open now")
    args = parser.parse_args(argv)
    try:
        home = home_uri(args.home)
        target = address_uri(args.address) if args.address is not None else home
    except ValueError as error:
        parser.error(str(error))
    return args.app_id, home, target
