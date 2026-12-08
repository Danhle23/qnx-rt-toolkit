"""Pure-stdlib ELF64 static dynamic-heap and blocking-call auditor for QNX/POSIX binaries."""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ELF_MAGIC = b"\x7fELF"
EI_CLASS_64 = 2
EI_DATA_LSB = 1
EI_DATA_MSB = 2

SHT_SYMTAB = 2
SHT_DYNSYM = 11
SHN_UNDEF = 0

ELF64_EHDR_SIZE = 64
ELF64_SHDR_SIZE = 64
ELF64_SYM_SIZE = 24

MACHINE_NAMES: Dict[int, str] = {
    0x3E: "EM_X86_64",
    0xB7: "EM_AARCH64",
    0xF3: "EM_RISCV",
    0x28: "EM_ARM",
}

FORBIDDEN_HEAP_SYMBOLS: Set[str] = {
    "malloc",
    "calloc",
    "realloc",
    "free",
    "aligned_alloc",
    "posix_memalign",
    "memalign",
    "valloc",
    "pvalloc",
    "_Znwm",
    "_Znam",
    "_ZdlPv",
    "_ZdaPv",
    "_ZnwmSt11align_val_t",
    "_ZnamSt11align_val_t",
    "_ZdlPvSt11align_val_t",
}

BLOCKING_SYNC_SYMBOLS: Set[str] = {
    "pthread_mutex_lock",
    "pthread_mutex_init",
}

SLEEP_WARNING_SYMBOLS: Set[str] = {
    "sleep",
    "usleep",
    "nanosleep",
}


def _read_c_string(strtab: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(strtab):
        return ""
    end = strtab.find(b"\x00", offset)
    if end == -1:
        end = len(strtab)
    return strtab[offset:end].decode("utf-8", errors="replace")


def _strip_symbol_version(name: str) -> str:
    return name.split("@", 1)[0]


def audit_elf64_bytes(
    data: bytes,
    path_label: str = "<memory>",
    strict_rt: bool = False,
    allow_stripped: bool = False,
) -> Tuple[Dict[str, Any], int]:
    """Audit raw bytes of an ELF64 object or executable.

    Returns (report_dict, exit_code).
    Exit codes:
      0 - clean (or stripped with allow_stripped=True)
      1 - forbidden heap or strict-RT blocking sync symbols found
      2 - invalid/non-ELF64/truncated file or stripped_no_symbols
    """
    base_report: Dict[str, Any] = {
        "file": path_label,
        "status": "error",
        "error": None,
        "elf_class": None,
        "endianness": None,
        "machine": None,
        "total_symbols": 0,
        "undefined_symbols_count": 0,
        "defined_symbols_count": 0,
        "heap_violations": [],
        "blocking_sync_violations": [],
        "sleep_warnings": [],
    }

    if len(data) < ELF64_EHDR_SIZE:
        base_report["error"] = "truncated_elf_header"
        return base_report, 2

    if data[:4] != ELF_MAGIC:
        base_report["error"] = "not_an_elf_file"
        return base_report, 2

    ei_class = data[4]
    ei_data = data[5]
    if ei_class != EI_CLASS_64:
        base_report["elf_class"] = ei_class
        base_report["error"] = "not_elf64"
        return base_report, 2

    if ei_data == EI_DATA_LSB:
        endian = "<"
        base_report["endianness"] = "little"
    elif ei_data == EI_DATA_MSB:
        endian = ">"
        base_report["endianness"] = "big"
    else:
        base_report["error"] = "invalid_elf_endianness"
        return base_report, 2

    base_report["elf_class"] = "ELF64"

    (
        _e_type,
        e_machine,
        _e_version,
        _e_entry,
        _e_phoff,
        e_shoff,
        _e_flags,
        _e_ehsize,
        _e_phentsize,
        _e_phnum,
        e_shentsize,
        e_shnum,
        _e_shstrndx,
    ) = struct.unpack_from(f"{endian}HHIQQQIHHHHHH", data, 16)

    base_report["machine"] = MACHINE_NAMES.get(e_machine, f"0x{e_machine:x}")

    if e_shoff == 0 or e_shnum == 0:
        if allow_stripped:
            base_report["status"] = "pass"
            base_report["stripped"] = True
            return base_report, 0
        base_report["error"] = "stripped_no_symbols"
        return base_report, 2

    if e_shentsize < ELF64_SHDR_SIZE:
        base_report["error"] = "invalid_section_header_size"
        return base_report, 2

    sh_table_end = e_shoff + e_shnum * e_shentsize
    if e_shoff > len(data) or sh_table_end > len(data):
        base_report["error"] = "truncated_section_header_table"
        return base_report, 2

    sections: List[Tuple[int, int, int, int, int, int]] = []
    shdr_fmt = f"{endian}IIQQQQIIQQ"
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        (
            _sh_name,
            sh_type,
            _sh_flags,
            _sh_addr,
            sh_offset,
            sh_size,
            sh_link,
            _sh_info,
            _sh_addralign,
            sh_entsize,
        ) = struct.unpack_from(shdr_fmt, data, off)
        sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize, idx))

    sym_fmt = f"{endian}IBBHQQ"
    total_symbols = 0
    undefined_count = 0
    defined_count = 0
    heap_violations: List[Dict[str, Any]] = []
    blocking_violations: List[Dict[str, Any]] = []
    sleep_warnings: List[Dict[str, Any]] = []

    for sh_type, sh_offset, sh_size, sh_link, sh_entsize, sec_idx in sections:
        if sh_type not in (SHT_SYMTAB, SHT_DYNSYM):
            continue

        sec_label = ".symtab" if sh_type == SHT_SYMTAB else ".dynsym"
        entsize = ELF64_SYM_SIZE if sh_entsize == 0 else sh_entsize
        if entsize < ELF64_SYM_SIZE:
            base_report["error"] = "invalid_symbol_entry_size"
            return base_report, 2

        if sh_offset > len(data) or sh_offset + sh_size > len(data):
            base_report["error"] = "truncated_symbol_section"
            return base_report, 2

        if sh_link >= len(sections):
            base_report["error"] = "invalid_strtab_link"
            return base_report, 2

        _str_type, str_off, str_size, _str_link, _str_entsize, _str_idx = sections[sh_link]
        if str_off > len(data) or str_off + str_size > len(data):
            base_report["error"] = "truncated_string_table"
            return base_report, 2

        strtab = data[str_off : str_off + str_size]
        num_syms = sh_size // entsize

        for sym_idx in range(num_syms):
            sym_off = sh_offset + sym_idx * entsize
            st_name, st_info, _st_other, st_shndx, st_value, _st_size = struct.unpack_from(
                sym_fmt, data, sym_off
            )
            raw_name = _read_c_string(strtab, st_name)
            if not raw_name:
                continue

            total_symbols += 1
            is_undefined = st_shndx == SHN_UNDEF
            if is_undefined:
                undefined_count += 1
            else:
                defined_count += 1

            base_name = _strip_symbol_version(raw_name)
            entry = {
                "symbol": raw_name,
                "base_symbol": base_name,
                "section": sec_label,
                "section_index": sec_idx,
                "kind": "undefined_import" if is_undefined else "defined_symbol",
                "st_shndx": st_shndx,
                "st_type": st_info & 0x0F,
                "st_bind": (st_info >> 4) & 0x0F,
                "st_value": st_value,
            }

            if base_name in FORBIDDEN_HEAP_SYMBOLS:
                heap_violations.append(entry)
            elif strict_rt and base_name in BLOCKING_SYNC_SYMBOLS:
                blocking_violations.append(entry)
            elif strict_rt and base_name in SLEEP_WARNING_SYMBOLS:
                sleep_warnings.append(entry)

    base_report["total_symbols"] = total_symbols
    base_report["undefined_symbols_count"] = undefined_count
    base_report["defined_symbols_count"] = defined_count
    base_report["heap_violations"] = heap_violations
    base_report["blocking_sync_violations"] = blocking_violations
    base_report["sleep_warnings"] = sleep_warnings

    if total_symbols == 0:
        if allow_stripped:
            base_report["status"] = "pass"
            base_report["stripped"] = True
            return base_report, 0
        base_report["error"] = "stripped_no_symbols"
        return base_report, 2

    if heap_violations or blocking_violations:
        base_report["status"] = "fail"
        return base_report, 1

    base_report["status"] = "pass"
    return base_report, 0


def audit_elf64_file(
    path: Path,
    strict_rt: bool = False,
    allow_stripped: bool = False,
) -> Tuple[Dict[str, Any], int]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {
            "file": str(path),
            "status": "error",
            "error": f"io_error: {exc}",
        }, 2
    return audit_elf64_bytes(
        data,
        path_label=str(path),
        strict_rt=strict_rt,
        allow_stripped=allow_stripped,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit an ELF64 object or executable for dynamic heap and blocking RT symbols."
    )
    parser.add_argument("binary", type=Path, help="Path to ELF64 .o or executable binary")
    parser.add_argument(
        "--strict-rt",
        action="store_true",
        help="Also flag blocking synchronization symbols (pthread_mutex_*) and sleep warnings",
    )
    parser.add_argument(
        "--allow-stripped",
        action="store_true",
        help="Allow ELF64 binaries with zero .symtab/.dynsym symbols instead of failing",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    report, exit_code = audit_elf64_file(
        args.binary,
        strict_rt=args.strict_rt,
        allow_stripped=args.allow_stripped,
    )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"[{report['status'].upper()}] {report['file']} "
            f"(machine={report.get('machine')}, symbols={report.get('total_symbols', 0)}, "
            f"undefined={report.get('undefined_symbols_count', 0)}, "
            f"defined={report.get('defined_symbols_count', 0)})"
        )
        if report.get("error"):
            print(f"  error: {report['error']}", file=sys.stderr)
        for v in report.get("heap_violations", []):
            print(f"  heap violation: {v['symbol']} ({v['kind']} in {v['section']})")
        for v in report.get("blocking_sync_violations", []):
            print(f"  strict-rt sync violation: {v['symbol']} ({v['kind']} in {v['section']})")
        for w in report.get("sleep_warnings", []):
            print(f"  strict-rt sleep warning: {w['symbol']} ({w['kind']} in {w['section']})")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
