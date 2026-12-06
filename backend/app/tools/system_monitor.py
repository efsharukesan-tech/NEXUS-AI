import time
from typing import Any, Dict, Optional
import psutil


def _bytes_to_gb(value: int) -> float:
    return round(value / (1024 ** 3), 2)


def _format_uptime(seconds: float) -> str:
    total_seconds = int(seconds)
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def get_system_status() -> Dict[str, Any]:
    try:
        # CPU
        cpu_percent = psutil.cpu_percent(interval=0.5)
        cpu_cores = psutil.cpu_count(logical=True)

        # RAM
        mem = psutil.virtual_memory()
        ram_total_gb = _bytes_to_gb(mem.total)
        ram_used_gb = _bytes_to_gb(mem.used)
        ram_available_gb = _bytes_to_gb(mem.available)
        ram_percent = mem.percent

        # Disk (C: drive)
        disk = psutil.disk_usage("C:\\")
        disk_total_gb = _bytes_to_gb(disk.total)
        disk_used_gb = _bytes_to_gb(disk.used)
        disk_free_gb = _bytes_to_gb(disk.free)
        disk_percent = disk.percent

        # Battery (if available)
        battery_info: Optional[Dict[str, Any]] = None
        battery = psutil.sensors_battery()
        if battery is not None:
            battery_info = {
                "percent": round(battery.percent, 1),
                "plugged_in": battery.power_plugged,
            }

        # Processes & Uptime
        process_count = len(psutil.pids())
        uptime_seconds = time.time() - psutil.boot_time()

        return {
            "success": True,
            "cpu": {
                "usage_percent": cpu_percent,
                "logical_cores": cpu_cores,
            },
            "ram": {
                "usage_percent": ram_percent,
                "total_gb": ram_total_gb,
                "used_gb": ram_used_gb,
                "available_gb": ram_available_gb,
            },
            "disk_c": {
                "usage_percent": disk_percent,
                "total_gb": disk_total_gb,
                "used_gb": disk_used_gb,
                "free_gb": disk_free_gb,
            },
            "battery": battery_info,
            "running_process_count": process_count,
            "uptime": {
                "seconds": int(uptime_seconds),
                "formatted": _format_uptime(uptime_seconds),
            },
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to collect system metrics: {str(e)}",
        }