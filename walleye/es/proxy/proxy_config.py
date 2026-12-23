"""Prepare a proxy configuration and validate it with the core binary."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from proxy_stack import CONFIG_NAMES, CONTROLLER, LOCAL_ORIGINS, LOOPBACK


def controller_probe(value):
    text = str(value or CONTROLLER).strip()
    if not text:
        text = CONTROLLER
    if "://" not in text:
        text = "http://" + text
    parsed = urlsplit(text)
    port = parsed.port or 9090
    host = parsed.hostname or LOOPBACK
    probe_host = LOOPBACK if host in ("0.0.0.0", "::", "*", "") else host
    address = f"[{probe_host}]:{port}" if ":" in probe_host else f"{probe_host}:{port}"
    return {"address": address, "port": port, "listen": str(value or CONTROLLER).strip() or CONTROLLER}


def merge_origins(existing):
    if existing == "*" or (isinstance(existing, list) and "*" in existing):
        return existing
    if isinstance(existing, str) and existing.strip():
        origins = [existing.strip()]
    elif isinstance(existing, list):
        origins = [str(item) for item in existing if item]
    else:
        origins = []
    for origin in LOCAL_ORIGINS:
        if origin not in origins:
            origins.append(origin)
    return origins


def application_ports(core, data):
    """Report configured client ports without passing credentials or routes to the UI."""
    ports = []
    if core == "mihomo":
        for field, kind in (("mixed-port", "mixed"), ("port", "http"), ("socks-port", "socks")):
            port = data.get(field)
            if port and port != "0":
                ports.append({"type": kind, "port": port})
        listeners, port_field = data.get("listeners", []), "port"
    else:
        listeners, port_field = data.get("inbounds", []), "listen_port"
    for listener in listeners:
        kind = listener.get("type")
        if kind in ("http", "mixed", "socks"):
            if core == "sing-box" and kind == "http" and listener.get("tls", {}).get("enabled"):
                kind = "https"
            ports.append({"type": kind, "port": listener.get(port_field, 0)})
    return ports


def render_with_meta(core, source, secret):
    if core == "mihomo":
        data = yaml.safe_load(source)
        if not isinstance(data, dict):
            raise ValueError("Mihomo configuration must be a YAML mapping")
        controller = str(data.get("external-controller") or "").strip()
        if not controller:
            controller = CONTROLLER
            data["external-controller"] = controller
        effective_secret = str(data.get("secret") or "").strip()
        if not effective_secret:
            effective_secret = secret
            data["secret"] = effective_secret
        cors = data.get("external-controller-cors")
        if cors is None:
            data["external-controller-cors"] = {"allow-origins": list(LOCAL_ORIGINS)}
        elif isinstance(cors, dict):
            cors["allow-origins"] = merge_origins(cors.get("allow-origins"))
        meta = {**controller_probe(controller), "secret": effective_secret, "ports": application_ports(core, data)}
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True), meta

    data = json.loads(source)
    if not isinstance(data, dict):
        raise ValueError("sing-box configuration must be a JSON object")
    experimental = data.setdefault("experimental", {})
    if not isinstance(experimental, dict):
        raise ValueError("sing-box experimental must be a JSON object")
    api = experimental.setdefault("clash_api", {})
    if not isinstance(api, dict):
        raise ValueError("sing-box experimental.clash_api must be a JSON object")
    controller = str(api.get("external_controller") or "").strip()
    if not controller:
        controller = CONTROLLER
        api["external_controller"] = controller
    effective_secret = str(api.get("secret") or "").strip()
    if not effective_secret:
        effective_secret = secret
        api["secret"] = effective_secret
    api["access_control_allow_origin"] = merge_origins(api.get("access_control_allow_origin"))
    meta = {**controller_probe(controller), "secret": effective_secret, "ports": application_ports(core, data)}
    return json.dumps(data, ensure_ascii=False), meta


def render(core, source, secret):
    rendered, _ = render_with_meta(core, source, secret)
    return rendered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", choices=CONFIG_NAMES)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("state", type=Path)
    args = parser.parse_args()

    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    source = sys.stdin.buffer.read().decode("utf-8")
    secret = (credentials / "controller-secret").read_text().strip()
    try:
        config, meta = render_with_meta(args.core, source, secret)
    except (ValueError, TypeError, AttributeError, yaml.YAMLError) as error:
        parser.exit(1, f"{error}\n")

    path = args.runtime / CONFIG_NAMES[args.core]
    path.write_text(config)
    os.chmod(path, 0o600)
    controller_file = args.runtime / "controller.json"
    controller_file.write_text(json.dumps(meta, ensure_ascii=False) + "\n")
    os.chmod(controller_file, 0o640)
    if args.core == "mihomo":
        command = ["/usr/bin/mihomo", "-t", "-d", args.state, "-f", path]
    else:
        command = ["/usr/bin/sing-box", "check", "-D", args.state, "-c", path]
    return subprocess.run(command).returncode


if __name__ == "__main__":
    raise SystemExit(main())
