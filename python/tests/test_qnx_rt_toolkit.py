from __future__ import annotations

import json
import os
import stat
import struct
import tempfile
import unittest
from pathlib import Path
from typing import Iterable, Tuple

from qnx_rt_toolkit import elf_heap_audit, qemu_aarch64_flow, qnx_host_check


def build_synthetic_elf64(
    symtab_entries: Iterable[Tuple[str, int]] = (),
    dynsym_entries: Iterable[Tuple[str, int]] = (),
    e_machine: int = 0xB7,
) -> bytes:
    """Build a minimal valid little-endian ELF64 binary with optional .symtab and .dynsym."""
    sym_list = list(symtab_entries)
    dyn_list = list(dynsym_entries)

    sections_meta = [
        # (sh_type, data_bytes, link_idx, entsize)
        (0, b"", 0, 0),  # SHT_NULL
    ]

    if sym_list:
        strtab = bytearray(b"\x00")
        sym_bytes = bytearray(struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0))  # STN_UNDEF
        for name, shndx in sym_list:
            name_off = len(strtab)
            strtab.extend(name.encode("utf-8") + b"\x00")
            sym_bytes.extend(struct.pack("<IBBHQQ", name_off, 0x12, 0, shndx, 0x1000, 16))
        sym_idx = len(sections_meta)
        str_idx = sym_idx + 1
        sections_meta.append((elf_heap_audit.SHT_SYMTAB, bytes(sym_bytes), str_idx, 24))
        sections_meta.append((3, bytes(strtab), 0, 0))  # SHT_STRTAB

    if dyn_list:
        dynstr = bytearray(b"\x00")
        dyn_bytes = bytearray(struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0))  # STN_UNDEF
        for name, shndx in dyn_list:
            name_off = len(dynstr)
            dynstr.extend(name.encode("utf-8") + b"\x00")
            dyn_bytes.extend(struct.pack("<IBBHQQ", name_off, 0x12, 0, shndx, 0, 0))
        dyn_idx = len(sections_meta)
        dynstr_idx = dyn_idx + 1
        sections_meta.append((elf_heap_audit.SHT_DYNSYM, bytes(dyn_bytes), dynstr_idx, 24))
        sections_meta.append((3, bytes(dynstr), 0, 0))  # SHT_STRTAB

    ehdr_size = 64
    payload = bytearray()
    sh_records = []
    for sh_type, sec_data, sh_link, entsize in sections_meta:
        sh_offset = ehdr_size + len(payload) if sec_data else 0
        payload.extend(sec_data)
        sh_records.append((sh_type, sh_offset, len(sec_data), sh_link, entsize))

    e_shoff = ehdr_size + len(payload)
    shdrs = bytearray()
    for sh_type, sh_offset, sh_size, sh_link, entsize in sh_records:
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

    e_ident = struct.pack(
        "<4sBBBBB7x",
        b"\x7fELF",
        2,  # ELFCLASS64
        1,  # ELFDATA2LSB
        1,  # EV_CURRENT
        0,
        0,
    )
    ehdr = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        2,  # ET_EXEC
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
        len(sh_records),
        0,
    )
    return ehdr + bytes(payload) + bytes(shdrs)


class ElfHeapAuditTests(unittest.TestCase):
    def test_clean_aarch64_elf64_passes(self) -> None:
        blob = build_synthetic_elf64(
            symtab_entries=[("main", 1), ("qnx_jitter_step", 1)],
            dynsym_entries=[("clock_gettime", 0)],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_path = Path(tmpdir) / "clean_aarch64.elf"
            bin_path.write_bytes(blob)
            report, code = elf_heap_audit.audit_elf64_file(bin_path)

        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["machine"], "EM_AARCH64")
        self.assertEqual(report["total_symbols"], 3)
        self.assertEqual(report["defined_symbols_count"], 2)
        self.assertEqual(report["undefined_symbols_count"], 1)
        self.assertEqual(report["heap_violations"], [])

    def test_heap_symbols_detected_across_symtab_and_dynsym(self) -> None:
        blob = build_synthetic_elf64(
            symtab_entries=[("_Znwm", 1), ("ok_func", 1)],
            dynsym_entries=[("malloc@GLIBC_2.17", 0)],
        )
        report, code = elf_heap_audit.audit_elf64_bytes(blob)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(len(report["heap_violations"]), 2)
        kinds = {v["base_symbol"]: v["kind"] for v in report["heap_violations"]}
        self.assertEqual(kinds["_Znwm"], "defined_symbol")
        self.assertEqual(kinds["malloc"], "undefined_import")

    def test_strict_rt_flags_mutex_and_sleep_warnings(self) -> None:
        blob = build_synthetic_elf64(
            dynsym_entries=[("pthread_mutex_lock", 0), ("nanosleep", 0)],
        )
        report, code = elf_heap_audit.audit_elf64_bytes(blob, strict_rt=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(report["blocking_sync_violations"]), 1)
        self.assertEqual(report["blocking_sync_violations"][0]["base_symbol"], "pthread_mutex_lock")
        self.assertEqual(len(report["sleep_warnings"]), 1)
        self.assertEqual(report["sleep_warnings"][0]["base_symbol"], "nanosleep")

    def test_stripped_elf_fails_unless_allow_stripped(self) -> None:
        stripped_blob = build_synthetic_elf64(symtab_entries=[], dynsym_entries=[])
        report, code = elf_heap_audit.audit_elf64_bytes(stripped_blob)
        self.assertEqual(code, 2)
        self.assertEqual(report["error"], "stripped_no_symbols")

        allowed_report, allowed_code = elf_heap_audit.audit_elf64_bytes(
            stripped_blob, allow_stripped=True
        )
        self.assertEqual(allowed_code, 0)
        self.assertEqual(allowed_report["status"], "pass")
        self.assertTrue(allowed_report.get("stripped"))

    def test_negative_non_elf_and_truncated_inputs(self) -> None:
        macho_magic = b"\xcf\xfa\xed\xfe" + b"\x00" * 80
        report_macho, code_macho = elf_heap_audit.audit_elf64_bytes(macho_magic)
        self.assertEqual(code_macho, 2)
        self.assertEqual(report_macho["error"], "not_an_elf_file")

        report_short, code_short = elf_heap_audit.audit_elf64_bytes(b"\x7fELF\x02")
        self.assertEqual(code_short, 2)
        self.assertEqual(report_short["error"], "truncated_elf_header")


class QnxHostCheckTests(unittest.TestCase):
    def test_default_host_mode_reports_ready_or_missing_without_crashing(self) -> None:
        report = qnx_host_check.inspect_host(env={"PATH": os.environ.get("PATH", "")})
        self.assertIn(report["status"], ("HOST_VERIFICATION_READY", "MISSING_HOST_TOOLS"))
        self.assertFalse(report["readiness"]["qnx_sdp_ready"])

    def test_fake_qnx_sdp_layout_achieves_qnx_full_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            qnx_host = root / "host"
            qnx_target = root / "target"
            host_bin = qnx_host / "usr" / "bin"
            host_bin.mkdir(parents=True)
            (qnx_target / "aarch64le" / "lib").mkdir(parents=True)
            (qnx_target / "usr" / "include" / "sys").mkdir(parents=True)

            # Create fake executables for host tools + qcc
            for tool in ("clang++", "cmake", "python3", "qcc"):
                tool_path = host_bin / tool
                tool_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                tool_path.chmod(tool_path.stat().st_mode | stat.S_IXUSR)

            (qnx_target / "aarch64le" / "lib" / "libc.so").write_bytes(b"")
            (qnx_target / "usr" / "include" / "sys" / "neutrino.h").write_text("", encoding="utf-8")

            env = {
                "PATH": str(host_bin),
                "QNX_HOST": str(qnx_host),
                "QNX_TARGET": str(qnx_target),
            }
            report = qnx_host_check.inspect_host(env=env, home_dir=root)
            self.assertEqual(report["status"], "QNX_FULL_READY")
            self.assertTrue(report["readiness"]["qnx_sdp_ready"])
            self.assertTrue(report["qnx_env"]["target_libc_so"])
            self.assertTrue(report["qnx_env"]["target_sys_neutrino_h"])

    def test_missing_tools_classified_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            report = qnx_host_check.inspect_host(env={"PATH": tmpdir}, home_dir=Path(tmpdir))
            self.assertEqual(report["status"], "MISSING_HOST_TOOLS")
            self.assertFalse(report["readiness"]["host_tools_ready"])


class QemuAarch64FlowTests(unittest.TestCase):
    def test_host_aware_accel_default(self) -> None:
        self.assertEqual(qemu_aarch64_flow.resolve_accel("auto", "Darwin", "arm64"), "hvf")
        self.assertEqual(qemu_aarch64_flow.resolve_accel("auto", "Linux", "x86_64"), "tcg")
        self.assertEqual(qemu_aarch64_flow.resolve_accel("kvm", "Linux", "aarch64"), "kvm")

    def test_port_validation(self) -> None:
        with self.assertRaises(ValueError):
            qemu_aarch64_flow.validate_ssh_port(0)
        with self.assertRaises(ValueError):
            qemu_aarch64_flow.validate_ssh_port(65536)
        self.assertEqual(qemu_aarch64_flow.validate_ssh_port(2222), 2222)

    def test_dry_run_vs_launch_missing_ifs(self) -> None:
        missing_ifs = Path("/tmp/nonexistent_qnx_ifs_image_12345.ifs")
        # Dry-run succeeds with ifs_exists=False and warning
        code_dry = qemu_aarch64_flow.main(
            ["--ifs", str(missing_ifs), "--accel", "tcg", "--ssh-port", "2222", "--dry-run", "--json"]
        )
        self.assertEqual(code_dry, 0)

        cmd, meta = qemu_aarch64_flow.build_qemu_command(
            ifs_path=missing_ifs,
            disk_path=Path("/tmp/qnx_disk.img"),
            accel="auto",
            ssh_port=2222,
            host_system="Linux",
            host_machine="x86_64",
        )
        self.assertIn("-accel", cmd)
        self.assertEqual(meta["accel_resolved"], "tcg")
        self.assertFalse(meta["ifs_exists"])
        self.assertTrue(len(meta["warnings"]) >= 1)
        self.assertIn("hostfwd=tcp::2222-:22", meta["command_shell"])

        # Launch mode fails cleanly with exit 2 when IFS does not exist
        code_launch = qemu_aarch64_flow.main(["--ifs", str(missing_ifs), "--accel", "tcg"])
        self.assertEqual(code_launch, 2)

    def test_parse_serial_report_json_and_kv(self) -> None:
        json_log = (
            "QNX Neutrino 8.0 Boot\r\n"
            '{"sample_count":50,"interval_count":49,"expected_period_ns":100000,"p99_jitter_ns":18000}\r\n'
            "# "
        )
        parsed_json = qemu_aarch64_flow.parse_serial_report(json_log)
        self.assertIsNotNone(parsed_json)
        assert parsed_json is not None
        self.assertEqual(parsed_json["format"], "json")
        self.assertEqual(parsed_json["metrics"]["interval_count"], 49)

        kv_log = "samples=100 intervals=99 expected_ns=1000000 p99_ns=24000 deadline_misses=0\n"
        parsed_kv = qemu_aarch64_flow.parse_serial_report(kv_log)
        self.assertIsNotNone(parsed_kv)
        assert parsed_kv is not None
        self.assertEqual(parsed_kv["format"], "kv")
        self.assertEqual(parsed_kv["metrics"]["p99_ns"], 24000)

        self.assertIsNone(qemu_aarch64_flow.parse_serial_report("booting kernel...\nready.\n"))


if __name__ == "__main__":
    unittest.main()
