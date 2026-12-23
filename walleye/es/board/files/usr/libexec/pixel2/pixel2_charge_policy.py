"""Charge and voltage-sag policy for the Debian watchdog owner."""
from pixel2_charge_mode import atomic_write

CHARGE_WINDOWS = {'server-guard': (70, 80), 'daily-85': (84, 85), 'travel-100': (99, 100)}


def write_value(path, value):
    path.write_text(f'{value}\n')


class ChargePolicy:
    def __init__(self, sysfs, config, runtime):
        supply = sysfs / 'class/power_supply'
        self.behaviour = supply / 'pmi8998-charger/charge_behaviour'
        self.bms = supply / 'bms'
        self.config = config
        self.bypass_file = runtime / 'bypass-state'
        self.bypass_state = None
        self.bypass_low_samples = 0
        self.cpu = sysfs / 'devices/system/cpu/cpufreq/policy4'
        self.gpu_limit = sysfs / 'class/devfreq/5000000.gpu/max_freq'
        self.original_limits = {}
        self.sag_tier = 0
        self.sag_low_samples = 0

    def inhibit(self):
        write_value(self.behaviour, 'inhibit-charge')

    def sample(self):
        temp, capacity, voltage = (int((self.bms / name).read_text())
                                   for name in ('temp', 'capacity', 'voltage_now'))
        if not (-100 <= temp < 500 and 0 <= capacity <= 100 and 3000000 <= voltage <= 4450000):
            raise ValueError(f'Invalid battery telemetry: temp={temp} capacity={capacity} voltage={voltage}')
        return temp, capacity, voltage

    def charge_limits(self, selection, mode, online, temp, capacity, voltage):
        if self.bypass_state is None:
            try:
                self.bypass_state = self.bypass_file.read_text().strip()
            except FileNotFoundError:
                self.bypass_state = 'idle'
            if self.bypass_state not in ('idle', 'hold', 'recharge'):
                raise ValueError(f'Invalid Pixel 2 bypass state: {self.bypass_state}')
        previous = self.bypass_state
        if selection == 'bypass':
            mode = self.bypass_limits(online, temp, capacity, voltage)
        else:
            self.bypass_state = 'idle'
            self.bypass_low_samples = 0
            start_at, stop_at = CHARGE_WINDOWS[selection]
            if temp < 0 or temp >= 450 or capacity >= stop_at:
                mode = 'inhibit-charge'
            elif temp <= 400 and capacity <= start_at:
                mode = 'auto'
        if self.bypass_state != previous:
            atomic_write(self.bypass_file, self.bypass_state)
        return mode

    def bypass_limits(self, online, temp, capacity, voltage):
        if not online:
            self.bypass_low_samples = 0
            if self.bypass_state == 'hold':
                self.bypass_state = 'idle'
            return 'inhibit-charge'

        if voltage >= 3480000:
            self.bypass_low_samples = 0
        else:
            self.bypass_low_samples = min(2, self.bypass_low_samples + 1)
        if (capacity <= 15 or self.bypass_low_samples >= 2
                or (self.bypass_state == 'idle' and capacity < 20)):
            self.bypass_state = 'recharge'
        if 0 <= temp < 450:
            if self.bypass_state == 'recharge':
                if capacity >= 25 and voltage >= 3650000:
                    self.bypass_state = 'hold'
                elif temp <= 400:
                    return 'auto'
            elif voltage >= 3480000:
                self.bypass_state = 'hold'
        return 'inhibit-charge'

    def restore_sag_limits(self):
        for path, original in self.original_limits.items():
            write_value(path, original)
        self.original_limits.clear()
        self.sag_tier = self.sag_low_samples = 0

    def sag_guard(self, online, capacity, voltage):
        if online or (self.config / 'disable-sag-guard').exists() or (voltage >= 3650000 and capacity >= 40):
            self.restore_sag_limits()
            return
        self.sag_low_samples = self.sag_low_samples + 1 if voltage < 3400000 else 0
        if capacity < 20 or self.sag_low_samples >= 2:
            self.sag_tier = 2
        elif self.sag_tier == 0 and (voltage < 3550000 or capacity < 35):
            self.sag_tier = 1
        if self.sag_tier == 0:
            return

        ceiling = 1190400 if self.sag_tier == 2 else 1804800
        cpu_limit = self.cpu / 'scaling_max_freq'
        # The drivers can finish registering after the first health sample.
        if cpu_limit.exists():
            current = int(cpu_limit.read_text())
            if current > ceiling:
                frequencies = map(int, (self.cpu / 'scaling_available_frequencies').read_text().split())
                cap = max(frequency for frequency in frequencies if frequency <= ceiling)
                self.original_limits.setdefault(cpu_limit, current)
                write_value(cpu_limit, cap)
        if self.sag_tier == 2 and self.gpu_limit.exists():
            current = int(self.gpu_limit.read_text())
            if current > 257001000:
                self.original_limits.setdefault(self.gpu_limit, current)
                # devfreq rounds the PM QoS ceiling up to the next kHz.
                write_value(self.gpu_limit, 257000024)
