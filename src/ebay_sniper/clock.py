"""An accurate clock: the system clock corrected against NTP."""

import socket
import struct
import time
from dataclasses import dataclass

NTP_SERVERS = ("time.apple.com", "time.google.com", "pool.ntp.org")
NTP_EPOCH = 2208988800  # seconds from 1900 to 1970


@dataclass
class Clock:
    offset: float = 0.0  # seconds to add to the system clock
    uncertainty: float = 0.5  # seconds; large until synced

    def now(self) -> float:
        """Corrected Unix time."""
        return time.time() + self.offset

    def sync(self) -> bool:
        """Measure the system clock against NTP. Keeps the old values on failure."""
        best = None
        for server in NTP_SERVERS:
            for _ in range(4):
                sample = _ntp_sample(server)
                if sample and (best is None or sample[1] < best[1]):
                    best = sample
            if best:
                break
        if not best:
            return False
        self.offset, delay = best
        self.uncertainty = delay / 2 + 0.005
        return True


def ntp_offset(t1: float, t2: float, t3: float, t4: float) -> tuple[float, float]:
    """Clock offset and round-trip delay from the four NTP timestamps."""
    return ((t2 - t1) + (t3 - t4)) / 2, (t4 - t1) - (t3 - t2)


def _ntp_sample(server: str, timeout: float = 1.0):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            t1 = time.time()
            sock.sendto(b"\x23" + 47 * b"\0", (server, 123))  # NTPv4 client request
            data, _ = sock.recvfrom(48)
            t4 = time.time()
    except OSError:
        return None
    # Stratum 1-15 and a transmit time: a real answer, not a refusal ("kiss-o'-death").
    if len(data) < 48 or not 1 <= data[1] <= 15 or not any(data[40:48]):
        return None
    t2, t3 = (_ntp_time(data[i : i + 8]) for i in (32, 40))
    return ntp_offset(t1, t2, t3, t4)


def _ntp_time(raw: bytes) -> float:
    seconds, fraction = struct.unpack("!II", raw)
    return seconds - NTP_EPOCH + fraction / 2**32
