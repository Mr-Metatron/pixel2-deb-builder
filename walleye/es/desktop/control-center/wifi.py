# SPDX-License-Identifier: GPL-3.0-only
"""Discover and join Wi-Fi on the panel's worker thread using libnm."""
import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface
import socket
import time

import gi

gi.require_version("NM", "1.0")
from gi.events import GLibEventLoop
from gi.repository import Gio, GLib, NM
from telemetry import INSTALLED


Security = getattr(NM, "80211ApSecurityFlags")
Flags = getattr(NM, "80211ApFlags")


@dataclass(frozen=True)
class Network:
    name: str
    path: str | None
    identity: bytes
    security: str
    strength: int | None
    profile: str | None
    connected: bool


class JoinError(RuntimeError):
    """An actionable connection failure safe to display in the panel."""


@dataclass(frozen=True)
class ManualIPv4:
    address: str
    prefix: int
    gateway: str
    dns: str

    def error(self):
        for name, value in (("address", self.address), ("gateway", self.gateway), ("DNS server", self.dns)):
            if not value and name != "address":
                continue
            ip = Gio.InetAddress.new_from_string(value)
            if not ip or ip.get_family() != Gio.SocketFamily.IPV4 or ip.get_is_any() or ip.get_is_multicast():
                return f"Enter a valid IPv4 {name}."
        interface = IPv4Interface((self.address, self.prefix))
        subnet = interface.network
        if self.prefix < 31 and interface.ip in (subnet.network_address, subnet.broadcast_address):
            return "Choose a host address in this subnet."
        if self.gateway and IPv4Address(self.gateway) not in subnet:
            return "The gateway must be on the same subnet."
        if self.gateway == self.address:
            return "The gateway and phone need different addresses."

    def apply(self, connection):
        ipv4 = NM.SettingIP4Config.new()
        ipv4.props.method = "manual"
        ipv4.props.may_fail = False
        ipv4.add_address(NM.IPAddress.new(socket.AF_INET, self.address, self.prefix))
        if self.gateway:
            ipv4.props.gateway = self.gateway
        else:
            ipv4.props.never_default = True
            # A local-only Wi-Fi link must not replace the USB uplink.
            ipv6 = NM.SettingIP6Config.new()
            ipv6.props.method = "auto"
            ipv6.props.never_default = True
            connection.add_setting(ipv6)
        if self.dns:
            ipv4.add_dns(self.dns)
        connection.add_setting(ipv4)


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
                and c.get_setting_wireless().props.mode in (None, "infrastructure")
                and not c.get_flags() & NM.SettingsConnectionFlags.VOLATILE]
    current = device.get_active_access_point() if device.get_state() == NM.DeviceState.ACTIVATED else None
    active = device.get_active_connection() if current else None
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
        saved = next((c.get_uuid() for c in profiles if ap.connection_valid(c)
                      and (ap != current or c.get_uuid() == active.get_uuid())), None)
        networks[key] = Network(NM.utils_ssid_to_utf8(raw), ap.get_path(), raw, mode,
                                ap.get_strength(), saved, ap == current)
    result = sorted(networks.values(), key=lambda n: (not n.connected, not n.profile, -n.strength, n.name))
    if INSTALLED:
        # Owners must be able to forget a network even after leaving its range.
        visible = {n.profile for n in result}
        for saved in profiles:
            if saved.get_uuid() not in visible and not saved.get_unsaved():
                raw = saved.get_setting_wireless().get_ssid().get_data()
                result.append(Network(saved.get_id(), None, raw, "Saved", None, saved.get_uuid(), False))
    return result


def new_profile(network, password, manual=None, remember=False):
    connection = NM.SimpleConnection.new()
    settings = NM.SettingConnection.new()
    settings.props.type = NM.SETTING_WIRELESS_SETTING_NAME
    settings.props.id = network.name
    settings.props.uuid = NM.utils_uuid_generate()
    settings.props.autoconnect = False
    settings.props.auth_retries = 1
    if not remember:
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
    if manual:
        manual.apply(connection)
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


async def forget(client, device, network):
    saved = client.get_connection_by_uuid(network.profile)
    if (not INSTALLED or not saved or not saved.get_setting_wireless()
            or saved.get_setting_wireless().get_ssid().get_data() != network.identity):
        raise LookupError("The saved network changed.")
    active = device.get_active_connection()
    if active and active.get_uuid() == network.profile:
        await disconnect(client, active)
    await saved.delete_async(None)


async def set_connection(client, device, network, password, cancel, manual=None, remember=False):
    if remember and not INSTALLED:
        raise ValueError("Saving networks requires an installed system.")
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
        profile = new_profile(network, password, manual, remember)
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
        reason = device.get_state_reason()
        if reason == NM.DeviceStateReason.SSID_NOT_FOUND:
            raise JoinError("No reply from the network. Check the hotspot or router, then tap Refresh.")
        if (active.get_state_reason() == NM.ActiveConnectionStateReason.IP_CONFIG_INVALID or
                reason in (NM.DeviceStateReason.IP_CONFIG_UNAVAILABLE, NM.DeviceStateReason.DHCP_FAILED)):
            if manual:
                raise JoinError("Could not use that address. Check the address and prefix.")
            raise JoinError("Wi-Fi joined, but no IP address was assigned. Check DHCP or use Manual IPv4.")
        raise RuntimeError("Wi-Fi connection failed.")
    if remember and not network.profile and not cancel.is_cancelled():
        # Authenticate in memory first. Only a successful join is eligible
        # for persistent storage and automatic connection before login.
        saved = active.get_connection()
        saved.get_setting_connection().props.autoconnect = True
        await saved.commit_changes_async(True, None)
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
