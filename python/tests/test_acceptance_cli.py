from __future__ import annotations

import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Iterable, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = REPO_ROOT / "python"
CPP_INCLUDE = REPO_ROOT / "cpp" / "include"
CPP_SRC = REPO_ROOT / "cpp" / "src" / "jitter_analyzer.cpp"


def _build_minimal_elf64(
    symtab_entries: Iterable[Tuple[str, int]],
    e_machine: int = 0xB7,
) -> bytes:
    """Create a minimal valid little-endian ELF64 binary for black-box CLI subprocess tests."""
    sym_list = list(symtab_entries)
    strtab = bytearray(b"\x00")
    sym_bytes = bytearray(struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0))
    for name, shndx in sym_list:
        name_off = len(strtab)
        strtab.extend(name.encode("utf-8") + b"\x00")
        sym_bytes.extend(struct.pack("<IBBHQQ", name_off, 0x12, 0, shndx, 0x1000, 16))

    ehdr_size = 64
    sec0 = (0, 0, 0, 0, 0)  # SHT_NULL
    sym_off = ehdr_size
    str_off = sym_off + len(sym_bytes)
    e_shoff = str_off + len(strtab)

    sections = [
        sec0,
        (2, sym_off, len(sym_bytes), 2, 24),  # SHT_SYMTAB -> strtab idx 2
        (3, str_off, len(strtab), 0, 0),      # SHT_STRTAB
    ]
    shdrs = bytearray()
    for sh_type, sh_offset, sh_size, sh_link, entsize in sections:
        shdrs.extend(
            struct.pack(
                "<IIQQQQIIQQ",
                0,
                sh_type,
                0,
                0,
                sh_offset,
                sh_size,
                sh_link,
                0,
                8,
                entsize,
            )
        )

    e_ident = struct.pack("<4sBBBBB7x", b"\x7fELF", 2, 1, 1, 0, 0)
    ehdr = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        2,
        e_machine,
        1,
        0x400000,
        0,
        e_shoff,
        0,
        64,
        56,
        0,
        64,
        len(sections),
        0,
    )
    return ehdr + bytes(sym_bytes) + bytes(strtab) + bytes(shdrs)


def _subproc_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{PYTHON_DIR}{os.pathsep}{existing}" if existing else str(PYTHON_DIR)
    )
    return env


class BlackBoxCliAcceptanceTests(unittest.TestCase):
    def test_jitter_cli_csv_replay_and_live_json(self) -> None:
        compiler = shutil.which("clang++") or shutil.which("g++")
        self.assertIsNotNone(compiler, "A C++17 compiler (clang++ or g++) is required")
        assert compiler is not None

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cli_bin = tmp / "qnx_rt_jitter"
            compile_proc = subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Wconversion",
                    "-Wshadow",
                    "-Werror",
                    "-fsanitize=undefined",
                    f"-I{CPP_INCLUDE}",
                    str(CPP_SRC),
                    "-o",
                    str(cli_bin),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                compile_proc.returncode,
                0,
                f"Compile failed:\n{compile_proc.stderr}",
            )

            # 1) Offline CSV replay with known timestamps (1000 us period, 1500 us deadline, 200 us spike)
            csv_path = tmp / "trace.csv"
            # Deltas: 1000us (0 jitter), 1100us (+100us), 850us (-150us), 1600us (+600us, spike + deadline miss),
            # plus 1 non-monotonic timestamp (3500000 < 4550000)
            csv_path.write_text(
                "\n".join(
                    [
                        "# timestamp_ns,note",
                        "1000000,t0",
                        "2000000,t1",
                        "3100000,t2",
                        "3950000,t3",
                        "5550000,t4",
                        "3500000,out_of_order",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            replay_proc = subprocess.run(
                [
                    str(cli_bin),
                    "--period-us",
                    "1000",
                    "--deadline-us",
                    "1500",
                    "--spike-us",
                    "200",
                    "--csv",
                    str(csv_path),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                replay_proc.returncode,
                0,
                f"CSV replay failed:\n{replay_proc.stderr}",
            )
            data = json.loads(replay_proc.stdout.strip())
            self.assertEqual(data["sample_count"], 6)
            self.assertEqual(data["interval_count"], 4)
            self.assertEqual(data["non_monotonic_anomalies"], 1)
            self.assertEqual(data["min_period_ns"], 850_000)
            self.assertEqual(data["max_period_ns"], 1_600_000)
            self.assertEqual(data["max_positive_jitter_ns"], 600_000)
            self.assertEqual(data["max_negative_jitter_ns"], -150_000)
            self.assertEqual(data["max_abs_jitter_ns"], 600_000)
            self.assertEqual(data["deadline_misses"], 1)
            self.assertEqual(data["spike_count"], 1)
            # Sorted abs jitters: [0, 100000, 150000, 600000] -> P50 rank 2 = 100000, P95/P99 rank 4 = 600000
            self.assertEqual(data["p50_jitter_ns"], 100_000)
            self.assertEqual(data["p99_jitter_ns"], 600_000)

            # 2) Live periodic execution with --json
            live_proc = subprocess.run(
                [
                    str(cli_bin),
                    "--period-us",
                    "1000",
                    "--iterations",
                    "12",
                    "--deadline-us",
                    "20000",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                live_proc.returncode,
                0,
                f"Live run failed:\n{live_proc.stderr}",
            )
            live_data = json.loads(live_proc.stdout.strip())
            self.assertEqual(live_data["sample_count"], 12)
            self.assertEqual(live_data["interval_count"], 11)
            self.assertEqual(live_data["non_monotonic_anomalies"], 0)
            self.assertGreaterEqual(live_data["min_period_ns"], 0)
            self.assertGreater(live_data["max_period_ns"], 0)
            self.assertGreater(live_data["mean_period_ns"], 0)

    def test_elf_heap_audit_cli_non_sanitizer_object_and_elf64_json(self) -> None:
        compiler = shutil.which("clang++") or shutil.which("g++")
        self.assertIsNotNone(compiler, "A C++17 compiler is required")
        assert compiler is not None

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            nosan_obj = tmp / "jitter_nosan.o"
            comp = subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-O2",
                    "-fno-exceptions",
                    "-fno-rtti",
                    "-Wall",
                    "-Wextra",
                    "-Wconversion",
                    "-Wshadow",
                    "-Werror",
                    f"-I{CPP_INCLUDE}",
                    "-c",
                    str(CPP_SRC),
                    "-o",
                    str(nosan_obj),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, f"Object compile failed:\n{comp.stderr}")

            magic = nosan_obj.read_bytes()[:4]
            if magic == b"\x7fELF":
                # Native ELF64 host (e.g., Linux): audit the compiled object directly and expect exit 0
                audit_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "qnx_rt_toolkit.elf_heap_audit",
                        str(nosan_obj),
                        "--json",
                    ],
                    cwd=str(REPO_ROOT),
                    env=_subproc_env(),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    audit_proc.returncode,
                    0,
                    f"ELF heap audit failed:\n{audit_proc.stdout}\n{audit_proc.stderr}",
                )
                report = json.loads(audit_proc.stdout)
                self.assertEqual(report["status"], "pass")
                self.assertEqual(report["heap_violations"], [])
                self.assertGreater(report["total_symbols"], 0)
            else:
                # Non-ELF host (e.g., macOS Mach-O): verify compiled .o has zero heap imports via nm -u
                # and verify elf_heap_audit CLI rejects Mach-O cleanly (exit 2) while passing a clean ELF64 (exit 0)
                nm_bin = shutil.which("nm")
                if nm_bin:
                    nm_proc = subprocess.run(
                        [nm_bin, "-u", str(nosan_obj)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(nm_proc.returncode, 0)
                    imported = set(nm_proc.stdout.splitlines())
                    for forbidden in ("_malloc", "_calloc", "_realloc", "_free", "__Znwm", "__Znam"):
                        self.assertNotIn(forbidden, imported)

                macho_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "qnx_rt_toolkit.elf_heap_audit",
                        str(nosan_obj),
                        "--json",
                    ],
                    cwd=str(REPO_ROOT),
                    env=_subproc_env(),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(macho_proc.returncode, 2)
                self.assertEqual(json.loads(macho_proc.stdout)["error"], "not_an_elf_file")

            # Always test CLI black-box exit 0 on a valid clean ELF64 artifact
            clean_elf = tmp / "qnx_clean_aarch64.o"
            clean_elf.write_bytes(
                _build_minimal_elf64([("main", 1), ("clock_gettime", 0)])
            )
            elf_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "qnx_rt_toolkit.elf_heap_audit",
                    str(clean_elf),
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=_subproc_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                elf_proc.returncode,
                0,
                f"Expected exit 0 on clean ELF64:\n{elf_proc.stdout}\n{elf_proc.stderr}",
            )
            elf_report = json.loads(elf_proc.stdout)
            self.assertEqual(elf_report["status"], "pass")
            self.assertEqual(elf_report["machine"], "EM_AARCH64")
            self.assertEqual(elf_report["heap_violations"], [])

    def test_qnx_host_check_cli_json(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "qnx_rt_toolkit.qnx_host_check", "--json"],
            cwd=str(REPO_ROOT),
            env=_subproc_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"qnx_host_check failed:\n{proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertIn(payload["status"], ("HOST_VERIFICATION_READY", "QNX_FULL_READY"))
        self.assertTrue(payload["readiness"]["host_tools_ready"])
        self.assertIn("tools", payload)
        self.assertIn("qnx_env", payload)

    def test_qemu_aarch64_flow_cli_dry_run_json(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "qnx_rt_toolkit.qemu_aarch64_flow",
                "--ifs",
                "/tmp/fake.ifs",
                "--dry-run",
                "--json",
            ],
            cwd=str(REPO_ROOT),
            env=_subproc_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"qemu_aarch64_flow failed:\n{proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "dry_run")
        self.assertEqual(payload["ifs_path"], "/tmp/fake.ifs")
        self.assertFalse(payload["ifs_exists"])
        self.assertGreaterEqual(len(payload["warnings"]), 1)
        self.assertEqual(payload["command"][0], "qemu-system-aarch64")
        expected_accel = (
            "hvf"
            if platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64")
            else "tcg"
        )
        self.assertEqual(payload["accel_resolved"], expected_accel)


if __name__ == "__main__":
    unittest.main()
