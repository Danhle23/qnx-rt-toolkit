"""Host environment and QNX 8.0 SDP readiness checker for macOS and Linux."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional


def _which_with_qnx(
    name: str,
    qnx_host: Optional[str],
    search_path: Optional[str] = None,
) -> Optional[str]:
    if qnx_host:
        candidate = Path(qnx_host) / "usr" / "bin" / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name, path=search_path)


def inspect_host(
    env: Optional[Mapping[str, str]] = None,
    home_dir: Optional[Path] = None,
    system_name: Optional[str] = None,
    machine_arch: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect host compilers, build tools, QEMU, and QNX 8.0 SDP configuration."""
    active_env = env if env is not None else os.environ
    home = home_dir if home_dir is not None else Path.home()
    sys_name = system_name if system_name is not None else platform.system()
    arch = machine_arch if machine_arch is not None else platform.machine()
    search_path = active_env.get("PATH")

    qnx_host = active_env.get("QNX_HOST") or None
    qnx_target = active_env.get("QNX_TARGET") or None
    qnx_conf = active_env.get("QNX_CONFIGURATION_EXCLUSIVE") or None
    qnx_dot_dir = home / ".qnx"

    tools: Dict[str, Optional[str]] = {
        "clang++": shutil.which("clang++", path=search_path),
        "g++": shutil.which("g++", path=search_path),
        "cmake": shutil.which("cmake", path=search_path),
        "python3": shutil.which("python3", path=search_path),
        "ssh": shutil.which("ssh", path=search_path),
        "scp": shutil.which("scp", path=search_path),
        "qemu-system-aarch64": shutil.which("qemu-system-aarch64", path=search_path),
        "qcc": _which_with_qnx("qcc", qnx_host, search_path=search_path),
        "nto-aarch64-le-g++": _which_with_qnx(
            "nto-aarch64-le-g++", qnx_host, search_path=search_path
        ),
        "aarch64-unknown-nto-qnx8.0.0-g++": _which_with_qnx(
            "aarch64-unknown-nto-qnx8.0.0-g++", qnx_host, search_path=search_path
        ),
    }

    target_libc_ok = False
    target_neutrino_h_ok = False
    if qnx_target:
        tpath = Path(qnx_target)
        target_libc_ok = (tpath / "aarch64le" / "lib" / "libc.so").exists()
        target_neutrino_h_ok = (tpath / "usr" / "include" / "sys" / "neutrino.h").exists()

    host_compiler_ok = bool(tools["clang++"] or tools["g++"])
    host_tools_ready = host_compiler_ok and bool(tools["cmake"]) and bool(tools["python3"])

    qnx_compiler_ok = bool(
        tools["qcc"]
        or tools["nto-aarch64-le-g++"]
        or tools["aarch64-unknown-nto-qnx8.0.0-g++"]
    )
    qnx_target_ok = target_libc_ok or target_neutrino_h_ok
    qnx_sdp_ready = bool(qnx_host and qnx_target and qnx_compiler_ok and qnx_target_ok)

    if qnx_sdp_ready and host_tools_ready:
        status = "QNX_FULL_READY"
    elif host_tools_ready:
        status = "HOST_VERIFICATION_READY"
    else:
        status = "MISSING_HOST_TOOLS"

    notes: List[str] = []
    if not host_tools_ready:
        notes.append("Install C++17 compiler (clang++ or g++), cmake, and python3.")
    if not qnx_sdp_ready:
        notes.append(
            "QNX 8.0 SDP not active in current environment; source qnxsdp-env.sh for aarch64le builds."
        )
    if not tools["qemu-system-aarch64"]:
        notes.append(
            "qemu-system-aarch64 not found on PATH; install QEMU to boot QNX IFS images locally."
        )

    return {
        "status": status,
        "host": {
            "os": sys_name,
            "arch": arch,
        },
        "tools": tools,
        "qnx_env": {
            "QNX_HOST": qnx_host,
            "QNX_TARGET": qnx_target,
            "QNX_CONFIGURATION_EXCLUSIVE": qnx_conf,
            "dot_qnx_exists": qnx_dot_dir.exists(),
            "target_libc_so": target_libc_ok,
            "target_sys_neutrino_h": target_neutrino_h_ok,
        },
        "readiness": {
            "host_tools_ready": host_tools_ready,
            "qnx_sdp_ready": qnx_sdp_ready,
            "qemu_ready": bool(tools["qemu-system-aarch64"]),
        },
        "notes": notes,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check host C++17 toolchain, QEMU, and QNX 8.0 SDP readiness."
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON readiness report")
    parser.add_argument(
        "--require-qnx",
        action="store_true",
        help="Exit non-zero unless QNX_FULL_READY is achieved",
    )
    args = parser.parse_args(argv)

    report = inspect_host()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Status: {report['status']} "
            f"({report['host']['os']} {report['host']['arch']})"
        )
        for name, path in report["tools"].items():
            state = path if path else "missing"
            print(f"  {name}: {state}")
        qenv = report["qnx_env"]
        print(
            f"  QNX_TARGET={qenv['QNX_TARGET'] or 'unset'} "
            f"(libc.so={qenv['target_libc_so']}, neutrino.h={qenv['target_sys_neutrino_h']})"
        )
        for note in report["notes"]:
            print(f"  note: {note}")

    if report["status"] == "MISSING_HOST_TOOLS":
        return 1
    if args.require_qnx and report["status"] != "QNX_FULL_READY":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
