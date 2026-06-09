#!/usr/bin/env python3
"""
Cross-platform environment checker.

Runs same on Win 10/11, macOS, Linux. Verifies prerequisites for the UI/UX
pipeline:
  - Python version, package imports
  - External binaries: sqlite3, git, node, npm, ollama
  - Network endpoints: Ollama, LiteLLM
  - GPU / Apple Silicon detection
  - Disk free + RAM

Ported from agent-mv check_env.py. UI/UX strips ffmpeg/ffprobe/comfyui
checks (not needed for FE generation).

Run:
    python scripts/check_env.py            # quick check, exit 0 on success
    python scripts/check_env.py --verbose  # full report
"""

from __future__ import annotations
import argparse
import importlib
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


OK = "[ OK ]"
WARN = "[WARN]"
FAIL = "[FAIL]"

REQUIRED_BINARIES = [
    "python3" if sys.platform != "win32" else "python",
    "sqlite3", "git", "node", "npm",
]
OPTIONAL_BINARIES = ["ollama", "huggingface-cli"]

REQUIRED_PACKAGES = ["openai", "requests"]
OPTIONAL_PACKAGES = ["litellm", "playwright", "beautifulsoup4", "huggingface_hub"]

ENDPOINTS = {
    "ollama":  ("localhost", 11434),
    "litellm": ("localhost", 4000),
}


def _check_bin(name: str) -> tuple[str, str]:
    p = shutil.which(name)
    if p:
        return OK, f"{name} -> {p}"
    return FAIL, f"{name} not found on PATH"


def _check_package(name: str) -> tuple[str, str]:
    try:
        m = importlib.import_module(name.replace("-", "_"))
        ver = getattr(m, "__version__", "?")
        return OK, f"import {name} ({ver})"
    except ImportError as e:
        return FAIL, f"import {name}: {e}"


def _check_port(host: str, port: int) -> tuple[str, str]:
    try:
        with socket.create_connection((host, port), timeout=2):
            return OK, f"{host}:{port} reachable"
    except (socket.timeout, ConnectionRefusedError, OSError):
        return WARN, f"{host}:{port} not listening (start the service if needed)"


def _check_gpu() -> tuple[str, str]:
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["system_profiler", "SPDisplaysDataType"],
                text=True, timeout=5)
            chip_lines = [l for l in out.splitlines() if "Chipset Model" in l]
            if chip_lines:
                return OK, "macOS GPU: " + ", ".join(l.strip() for l in chip_lines)
            return WARN, "macOS GPU info unavailable"
        except Exception as e:
            return WARN, f"macOS GPU detect failed: {e}"
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                 "--format=csv,noheader"],
                text=True, timeout=5)
            return OK, "NVIDIA GPU: " + out.strip().replace("\n", " | ")
        except Exception as e:
            return WARN, f"nvidia-smi failed: {e}"
    return WARN, "No NVIDIA GPU detected (CPU-only mode = slow for 30B Executor)"


def _check_disk() -> tuple[str, str]:
    try:
        usage = shutil.disk_usage(".")
        free_gb = usage.free / 1024**3
        if free_gb < 30:
            return FAIL, f"only {free_gb:.1f} GB free (need >= 100 GB for full Ollama model set)"
        if free_gb < 100:
            return WARN, f"{free_gb:.1f} GB free (recommended >= 100 GB)"
        return OK, f"{free_gb:.1f} GB free"
    except Exception as e:
        return WARN, f"disk usage check failed: {e}"


def _check_ram() -> tuple[str, str]:
    try:
        if sys.platform == "win32":
            out = subprocess.check_output(
                ["wmic", "ComputerSystem", "get", "TotalPhysicalMemory"],
                text=True)
            for line in out.splitlines():
                line = line.strip()
                if line.isdigit():
                    gb = int(line) / 1024**3
                    return (OK if gb >= 32 else WARN,
                            f"RAM: {gb:.1f} GB total (need >= 32 GB for co-loaded Executor+Reviewer)")
        elif sys.platform == "darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True)
            gb = int(out.strip()) / 1024**3
            return (OK if gb >= 32 else WARN,
                    f"RAM: {gb:.1f} GB total (need >= 32 GB for co-loaded Executor+Reviewer)")
        else:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        gb = kb / 1024**2
                        return (OK if gb >= 32 else WARN,
                                f"RAM: {gb:.1f} GB total (need >= 32 GB)")
        return WARN, "RAM detection unavailable"
    except Exception as e:
        return WARN, f"RAM check failed: {e}"


def _check_python() -> tuple[str, str]:
    v = sys.version_info
    if (v.major, v.minor) < (3, 10):
        return FAIL, f"Python {sys.version.split()[0]} (need >= 3.10)"
    return OK, f"Python {sys.version.split()[0]}"


def _check_devlog() -> tuple[str, str]:
    p = Path("logs/devlog.sqlite")
    if not p.exists():
        return WARN, "logs/devlog.sqlite missing — run from project root"
    return OK, f"devlog: {p.stat().st_size // 1024} KB"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    print(f"OS: {platform.system()} {platform.release()} ({platform.machine()})")
    print()

    sections = [
        ("Python runtime",    [_check_python()],                                        True),
        ("Required binaries", [_check_bin(b) for b in REQUIRED_BINARIES],              True),
        ("Optional binaries", [_check_bin(b) for b in OPTIONAL_BINARIES],              False),
        ("Required packages", [_check_package(p) for p in REQUIRED_PACKAGES],          True),
        ("Optional packages", [_check_package(p) for p in OPTIONAL_PACKAGES],          False),
        ("Service endpoints", [_check_port(h, p) for h, p in ENDPOINTS.values()],      False),
        ("Hardware",          [_check_gpu(), _check_ram(), _check_disk()],             True),
        ("Project state",     [_check_devlog()],                                       True),
    ]

    n_fail = 0
    for title, results, required in sections:
        print(f"=== {title} ===")
        for status, msg in results:
            # Optional sections downgrade FAIL → WARN so they don't block exit code.
            displayed = status if required else (WARN if status == FAIL else status)
            if displayed == FAIL:
                n_fail += 1
            if args.verbose or displayed != OK:
                print(f"  {displayed} {msg}")
            else:
                print(f"  {displayed} {msg.split(' -> ')[0] if ' -> ' in msg else msg.split(':')[0] if ':' in msg else msg}")
        print()

    print(f"Summary: {n_fail} blocker(s)")
    sys.exit(0 if n_fail == 0 else 1)


if __name__ == "__main__":
    main()
