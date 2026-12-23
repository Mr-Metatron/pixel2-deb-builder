"""USB input limits reported by the PMIC charger."""
from dataclasses import asdict, dataclass
import errno
import re


def read(path):
    return path.read_text().strip()


def sensor(path):
    try:
        value = read(path)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENODATA, errno.EOPNOTSUPP, errno.ENODEV, errno.EAGAIN, errno.EIO):
            return None
        raise
    return int(value) if re.fullmatch(r"-?\d+", value) else None


@dataclass(frozen=True)
class UsbInput:
    negotiated_ma: float | None
    aicl_ma: float | None

    @classmethod
    def measure(cls, charger, online):
        def milliamps(name):
            value = sensor(charger / name)
            return value / 1000 if value is not None and value >= 0 else None

        if online != 1:
            return cls(None, None)
        return cls(milliamps("input_current_limit"), milliamps("current_max"))

    @property
    def effective_ma(self):
        if self.negotiated_ma is None or self.aicl_ma is None:
            return None
        return min(self.negotiated_ma, self.aicl_ma)

    def details(self, online):
        limit = self.effective_ma
        watts = None if limit is None else limit * 5 / 1000
        def amps(ma):
            if ma is None:
                return "未知"
            if ma % 100:
                return f"{ma:g} mA"
            return f"{ma / 1000:.1f} A"
        source = None
        if online == 0:
            message = "未接电"
        else:
            readings = f"端口协商 {amps(self.negotiated_ma)}，硬件限流 {amps(self.aicl_ma)}"
            if limit is None:
                message = "未知 · " + readings
            else:
                source = ("input_current_limit" if self.negotiated_ma < self.aicl_ma else
                          "current_max" if self.aicl_ma < self.negotiated_ma else "input_current_limit+current_max")
                message = f"{amps(limit)}（按 5 V 估算 {watts:.1f} W）· {readings}"
        return {**asdict(self), "effective_ma": limit, "usb_input_limit_mA": limit,
                "usb_input_limit_source": source, "usb_input_max_W_at_5V": watts,
                "usb_input_message": message}
