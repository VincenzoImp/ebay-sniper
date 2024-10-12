"""Keep the computer awake while a bid is scheduled."""

import atexit
import os
import platform
import shutil
import subprocess


def keep_awake() -> bool:
    """Prevent idle sleep until this process exits. Returns False if unsupported."""
    system = platform.system()
    if system == "Darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        return True
    if system == "Windows":
        import ctypes

        es_continuous, es_system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | es_system_required)
        return True
    if shutil.which("systemd-inhibit"):
        process = subprocess.Popen(
            [
                "systemd-inhibit",
                "--what=idle:sleep",
                "--why=eBay bid scheduled",
                "sleep",
                "infinity",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        atexit.register(process.terminate)
        return True
    return False
