"""Stored charge selection, effective USB limits and bypass protection status."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time


PERSISTENT_MODES = ('server-guard', 'daily-85', 'bypass')
TRAVEL_MODE = 'travel-100'
TRAVEL_SECONDS = 4 * 60 * 60


def atomic_write(path, value):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(value + '\n')
            output.flush()
            os.fchmod(output.fileno(), 0o644)
            os.fsync(output.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class ChargeMode:
    def __init__(self, config=Path('/etc/pixel2'), runtime=Path('/run/pixel2'),
                 online=Path('/sys/class/power_supply/pmi8998-charger/online')):
        self.persistent = config / 'charge-mode'
        self.travel = runtime / 'charge-mode.json'
        self.online = online

    @contextmanager
    def lock(self, timeout=None):
        self.travel.parent.mkdir(mode=0o755, exist_ok=True)
        with (self.travel.parent / 'charge-mode.lock').open('a') as lock:
            if timeout is None:
                fcntl.flock(lock, fcntl.LOCK_EX)
            else:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError('Timed out waiting for the Pixel 2 charge-mode lock') from None
                        time.sleep(min(0.05, remaining))
            yield

    def usb_online(self):
        value = self.online.read_text().strip()
        if value not in ('0', '1'):
            raise ValueError(f'Unexpected USB online value: {value!r}')
        return value == '1'

    def persistent_mode(self):
        try:
            mode = self.persistent.read_text().strip()
        except FileNotFoundError:
            return 'server-guard'
        if mode not in PERSISTENT_MODES:
            raise ValueError(f'Invalid mode in {self.persistent}: {mode!r}')
        return mode

    def active_mode(self, now, *, update=False):
        persistent = self.persistent_mode()
        try:
            state = json.loads(self.travel.read_text())
        except FileNotFoundError:
            return persistent
        if now >= state['expires_boottime']:
            if update:
                self.travel.unlink()
            return persistent
        online = self.usb_online()
        if not online and state['seen_online']:
            if update:
                self.travel.unlink()
            return persistent
        if online and not state['seen_online'] and update:
            state['seen_online'] = True
            atomic_write(self.travel, json.dumps(state))
        return TRAVEL_MODE

    def set_mode(self, mode, now):
        if mode not in (*PERSISTENT_MODES, TRAVEL_MODE):
            raise ValueError(f'Invalid charge mode: {mode!r}')
        with self.lock():
            if mode == TRAVEL_MODE:
                state = {'expires_boottime': now + TRAVEL_SECONDS, 'seen_online': self.usb_online()}
                atomic_write(self.travel, json.dumps(state))
            else:
                self.persistent.parent.mkdir(mode=0o755, exist_ok=True)
                atomic_write(self.persistent, mode)
                self.travel.unlink(missing_ok=True)

    def selected_and_effective(self, now, *, update=False, usb=None):
        selected = self.active_mode(now, update=update)
        return selected, selected

    def details(self, now):
        from usb_input import UsbInput
        online = int(self.usb_online()) if self.online.exists() else None
        usb = UsbInput.measure(self.online.parent, online)
        selected, mode = self.selected_and_effective(now, usb=usb)
        limit = usb.effective_ma
        fallback = False
        if online and mode == 'bypass':
            state = self.travel.with_name('bypass-state')
            try:
                fallback = state.read_text().strip() == 'recharge'
            except FileNotFoundError:
                pass  # The watchdog has not yet entered bypass since boot.
        advisory = mode == 'bypass' and limit is not None and limit < 1500
        return {'charge_mode': mode, 'selected_charge_mode': selected, 'bypass_fallback_active': fallback,
                'usb_online': online, **usb.details(online),
                'bypass_low_input_advisory': advisory,
                'bypass_low_input_message': (
                    'USB 输入额度较低，重载时电池可能同时供电。请检查电源和线缆。'
                    if advisory else None)}
