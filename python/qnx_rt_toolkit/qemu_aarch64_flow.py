"""QEMU aarch64 command builder, accelerator resolver, and serial output parser for QNX 8.0."""

from __future__ import annotations

import argparse
import json
import platform
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VALID_ACCELS = ("auto", "hvf", "tcg", "kvm")

_KV_TOKEN_RE = re.compile(r"([a-zA-Z0-9_]+)=(-?\d+)")


def resolve_accel(
    requested: str = "auto",
    host_system: Optional[str] = None,
    host_machine: Optional[str] = None,
) -> str:
    if requested not in VALID_ACCELS:
        raise ValueError(f"Unsupported accelerator '{requested}'; expected one of {VALID_ACCELS}")
    if requested != "auto":
        return requested
    sys_name = host_system if host_system is not None else platform.system()
    arch = (host_machine if host_machine is not None else platform.machine()).lower()
    if sys_name == "Darwin" and arch in ("arm64", "aarch64"):
        return "hvf"
    return "tcg"


def validate_ssh_port(port: int) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or port < 1 or port > 65535:
        raise ValueError(f"SSH port must be in 1..65535, got {port!r}")
    return port


def build_qemu_command(
    ifs_path: Path,
    disk_path: Optional[Path] = None,
    accel: str = "auto",
    ssh_port: int = 2222,
    memory_mb: int = 1024,
    smp: int = 2,
    host_system: Optional[str] = None,
    host_machine: Optional[str] = None,
) -> Tuple[List[str], Dict[str, Any]]:
    """Build a validated qemu-system-aarch64 command line and metadata."""
    port = validate_ssh_port(ssh_port)
    resolved_accel = resolve_accel(
        requested=accel,
        host_system=host_system,
        host_machine=host_machine,
    )
    if memory_mb < 128 or memory_mb > 65536:
        raise ValueError(f"memory_mb out of range: {memory_mb}")
    if smp < 1 or smp > 64:
        raise ValueError(f"smp out of range: {smp}")

    cmd: List[str] = [
        "qemu-system-aarch64",
        "-M",
        "virt",
        "-cpu",
        "cortex-a57",
        "-smp",
        str(smp),
        "-m",
        f"{memory_mb}M",
        "-accel",
        resolved_accel,
        "-nographic",
        "-serial",
        "mon:stdio",
        "-netdev",
        f"user,id=net0,hostfwd=tcp::{port}-:22",
        "-device",
        "virtio-net-pci,netdev=net0",
        "-kernel",
        str(ifs_path),
    ]

    disk_exists: Optional[bool] = None
    if disk_path is not None:
        disk_exists = disk_path.exists()
        cmd.extend(
            [
                "-drive",
                f"file={disk_path},if=none,id=hd0,format=raw",
                "-device",
                "virtio-blk-device,drive=hd0",
            ]
        )

    ifs_exists = ifs_path.exists()
    warnings: List[str] = []
    if not ifs_exists:
        warnings.append(f"IFS kernel image does not exist on disk yet: {ifs_path}")
    if disk_path is not None and not disk_exists:
        warnings.append(f"Disk image does not exist on disk yet: {disk_path}")

    meta: Dict[str, Any] = {
        "accel_requested": accel,
        "accel_resolved": resolved_accel,
        "ssh_port": port,
        "ifs_path": str(ifs_path),
        "ifs_exists": ifs_exists,
        "disk_path": str(disk_path) if disk_path is not None else None,
        "disk_exists": disk_exists,
        "command": cmd,
        "command_shell": " ".join(shlex.quote(tok) for tok in cmd),
        "warnings": warnings,
    }
    return cmd, meta


def parse_serial_report(log_text: str) -> Optional[Dict[str, Any]]:
    """Extract qnx_rt_jitter JSON or key-value telemetry from QEMU serial logs."""
    for raw_line in log_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        start = line.find("{")
        end = line.rfind("}")
        if start != -1 and end > start:
            candidate = line[start : end + 1]
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict) and "interval_count" in parsed:
                return {
                    "format": "json",
                    "metrics": parsed,
                }

        if "intervals=" in line and "expected_ns=" in line:
            matches = _KV_TOKEN_RE.findall(line)
            if matches:
                metrics = {k: int(v) for k, v in matches}
                return {
                    "format": "kv",
                    "metrics": metrics,
                }
    return None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build or launch QNX 8.0 qemu-system-aarch64 workflow."
    )
    parser.add_argument("--ifs", required=True, type=Path, help="Path to QNX IFS image")
    parser.add_argument("--disk", type=Path, default=None, help="Optional raw virtio disk image")
    parser.add_argument(
        "--accel",
        choices=VALID_ACCELS,
        default="auto",
        help="QEMU hardware/software accelerator (default: auto)",
    )
    parser.add_argument("--ssh-port", type=int, default=2222, help="Host SSH forward port (1..65535)")
    parser.add_argument("--dry-run", action="store_true", help="Print command without launching QEMU")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    try:
        cmd, meta = build_qemu_command(
            ifs_path=args.ifs,
            disk_path=args.disk,
            accel=args.accel,
            ssh_port=args.ssh_port,
        )
    except ValueError as exc:
        err_payload = {"status": "error", "error": "invalid_arguments", "detail": str(exc)}
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        meta["status"] = "dry_run"
        if args.json:
            print(json.dumps(meta, indent=2))
        else:
            print(meta["command_shell"])
            for w in meta["warnings"]:
                print(f"warning: {w}", file=sys.stderr)
        return 0

    if not meta["ifs_exists"]:
        err_payload = {
            **meta,
            "status": "error",
            "error": "ifs_not_found",
        }
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"Error: IFS image not found: {args.ifs}", file=sys.stderr)
        return 2

    qemu_bin = shutil.which("qemu-system-aarch64")
    if qemu_bin is None:
        err_payload = {
            **meta,
            "status": "error",
            "error": "qemu_binary_not_found",
        }
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(
                "Error: qemu-system-aarch64 not found on PATH. Use --dry-run to preview command.",
                file=sys.stderr,
            )
        return 2

    proc = subprocess.run(cmd, check=False)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
