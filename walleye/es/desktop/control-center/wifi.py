# SPDX-License-Identifier: GPL-3.0-only
"""Discover and join Wi-Fi on the panel's worker thread using libnm."""
import asyncio
from dataclasses import dataclass
import time

import gi

gi.require_version("NM", "1.0")
from gi.events import GLibEventLoop
from gi.repository import GLib, NM


Security = getattr(NM, "80211ApSecurityFlags")
Flags = getattr(NM, "80211ApFlags")


@dataclass(frozen=True)
class Network:
    name: str
    path: str
    identity: bytes
    security: str
    strength: int
    profile: str | None
    connected: bool


def active_name(client):
    device = client.get_device_by_iface("wlan0")
    if not device or device.get_state() != NM.DeviceState.ACTIVATED:
        return None
    ap = device.get_active_access_point()
    if ap and ap.get_ssid():
        return NM.utils_ssid_to_utf8(ap.get_ssid().get_data())
    return None


def security_of(ap):
    rsn = ap.get_rsn_flags()
    if rsn & Security.KEY_MGMT_PSK:
        return "WPA2"
    if rsn & Security.KEY_MGMT_SAE:
        return "WPA3"
    if not (rsn or ap.get_wpa_flags() or ap.get_flags() & Flags.PRIVACY):
        return "Open"
    return "Other"


def available(client, device):
    profiles = [c for c in client.get_connections()
                if c.get_connection_type() == NM.SETTING_WIRELESS_SETTING_NAME
                and not c.get_flags() & NM.SettingsConnectionFlags.VOLATILE]
    current = device.get_active_access_point() if device.get_state() == NM.DeviceState.ACTIVATED else None
    networks = {}
    for ap in device.get_access_points():
        name = ap.get_ssid()
        if name is None or NM.utils_is_empty_ssid(name.get_data()):
            continue
        raw = name.get_data()
        mode = security_of(ap)
        # An open AP must never replace a secured one with the same name.
        key = (raw, mode)
        previous = networks.get(key)
        if previous and (previous.connected or (ap != current and previous.strength >= ap.get_strength())):
            continue
        saved = next((c.get_uuid() for c in profiles if ap.connection_valid(c)), None)
        networks[key] = Network(NM.utils_ssid_to_utf8(raw), ap.get_path(), raw, mode,
                                ap.get_strength(), saved, ap == current)
    return sorted(networks.values(), key=lambda n: (not n.connected, not n.profile, -n.strength, n.name))


def new_profile(network, password):
    connection = NM.SimpleConnection.new()
    settings = NM.SettingConnection.new()
    settings.props.type = NM.SETTING_WIRELESS_SETTING_NAME
    settings.props.id = network.name
    settings.props.uuid = NM.utils_uuid_generate()
    settings.props.autoconnect = False
    settings.props.auth_retries = 1
    settings.add_permission("user", GLib.get_user_name(), None)
    connection.add_setting(settings)
    wireless = NM.SettingWireless.new()
    wireless.props.ssid = GLib.Bytes.new(network.identity)
    wireless.props.mode = "infrastructure"
    connection.add_setting(wireless)
    if network.security != "Open":
        security = NM.SettingWirelessSecurity.new()
        security.props.key_mgmt = {"WPA2": "wpa-psk", "WPA3": "sae"}[network.security]
        security.add_proto("rsn")
        security.props.psk = password
        connection.add_setting(security)
    connection.verify()
    return connection


async def scan(client, device, refresh):
    last = device.get_last_scan()
    age = time.clock_gettime(time.CLOCK_BOOTTIME) * 1000 - last
    status = None
    if refresh and (last < 0 or age > 10000):
        finished = asyncio.Event()
        device.connect("notify::last-scan", lambda *_: finished.set())
        await device.request_scan_async(None)
        await asyncio.wait_for(finished.wait(), 12)
        status = "Scan complete"
    elif refresh:
        when = time.localtime(time.time() - age / 1000)
        status = time.strftime("Using scan from %H:%M:%S", when)
    return available(client, device), status


async def wait_for_state(active, pending, seconds, cancel=None):
    changed = asyncio.Event()
    signal = active.connect("state-changed", lambda *_: changed.set())
    loop = asyncio.get_running_loop()
    # The Cancel button belongs to GTK's thread, not this libnm context.
    wake = cancel.connect(lambda: loop.call_soon_threadsafe(changed.set)) if cancel else None
    try:
        async with asyncio.timeout(seconds):
            while active.get_state() in pending:
                if cancel and cancel.is_cancelled():
                    return None
                await changed.wait()
                changed.clear()
            return active.get_state()
    finally:
        if wake:
            cancel.disconnect(wake)
        active.disconnect(signal)


async def disconnect(client, active):
    await client.deactivate_connection_async(active, None)
    # NetworkManager can acknowledge Disconnect seconds before the link is down.
    state = await wait_for_state(active, (NM.ActiveConnectionState.ACTIVATING,
                                         NM.ActiveConnectionState.ACTIVATED,
                                         NM.ActiveConnectionState.DEACTIVATING), 12)
    if state != NM.ActiveConnectionState.DEACTIVATED:
        raise RuntimeError("Wi-Fi did not disconnect.")


async def set_connection(client, device, network, password, cancel):
    ap = device.get_access_point_by_path(network.path)
    if (not ap or not ap.get_ssid() or ap.get_ssid().get_data() != network.identity
            or security_of(ap) != network.security):
        raise LookupError("Network changed. Refresh the Wi-Fi list.")
    if network.connected:
        active = device.get_active_connection()
        if not active or device.get_active_access_point() != ap:
            raise LookupError("The active network changed.")
        return await disconnect(client, active)
    if cancel.is_cancelled():
        return False
    if network.profile:
        saved = client.get_connection_by_uuid(network.profile)
        if not saved or not ap.connection_valid(saved):
            raise LookupError("The saved network changed. Refresh the Wi-Fi list.")
        active = await client.activate_connection_async(saved, device, network.path, None)
    else:
        profile = new_profile(network, password)
        options = GLib.Variant("a{sv}", {"persist": GLib.Variant("s", "volatile")})
        result = asyncio.get_running_loop().create_future()
        client.add_and_activate_connection2(profile, device, network.path, options, None,
                                            lambda _, response: result.set_result(response))
        active, _ = client.add_and_activate_connection2_finish(await result)

    # Activation returns as soon as the request is accepted, before association and DHCP.
    try:
        state = await wait_for_state(active, (NM.ActiveConnectionState.ACTIVATING,
                                             NM.ActiveConnectionState.DEACTIVATING), 60, cancel)
    finally:
        # Cancel this specific request, leaving any other active network alone.
        if active.get_state() == NM.ActiveConnectionState.ACTIVATING:
            await disconnect(client, active)
    if state is None:
        return False
    if state != NM.ActiveConnectionState.ACTIVATED:
        raise RuntimeError("Wi-Fi connection failed.")
    return True


def run(operation, *args):
    # Keep libnm and its notifications off the GTK loop. Release the client
    # when the request ends, including when the panel is closed.
    async def request():
        client = await NM.Client.new_async(None)
        device = client.get_device_by_iface("wlan0")
        if not device or not client.wireless_get_enabled():
            raise RuntimeError("Wi-Fi is unavailable.")
        return await operation(client, device, *args)

    context = GLib.MainContext()
    context.push_thread_default()
    try:
        return asyncio.run(request(), loop_factory=lambda: GLibEventLoop(context))
    finally:
        context.pop_thread_default()
