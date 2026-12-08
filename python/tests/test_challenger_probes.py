from __future__ import annotations

import struct
import unittest
from typing import Iterable, Tuple

from qnx_rt_toolkit import elf_heap_audit


def build_synthetic_elf64_endian(
    endian: str = "<",
    symtab_entries: Iterable[Tuple[str, int]] = (),
    dynsym_entries: Iterable[Tuple[str, int]] = (),
    e_machine: int = 0xB7,
) -> bytes:
    """Build a minimal valid LE ('<') or BE ('>') ELF64 binary."""
    sym_list = list(symtab_entries)
    dyn_list = list(dynsym_entries)
    ei_data = 1 if endian == "<" else 2

    sections_meta = [
        (0, b"", 0, 0),  # SHT_NULL
    ]

    if sym_list:
        strtab = bytearray(b"\x00")
        sym_bytes = bytearray(struct.pack(f"{endian}IBBHQQ", 0, 0, 0, 0, 0, 0))
        for name, shndx in sym_list:
            name_off = len(strtab)
            strtab.extend(name.encode("utf-8") + b"\x00")
            sym_bytes.extend(
                struct.pack(f"{endian}IBBHQQ", name_off, 0x12, 0, shndx, 0x1000, 16)
            )
        sym_idx = len(sections_meta)
        str_idx = sym_idx + 1
        sections_meta.append((elf_heap_audit.SHT_SYMTAB, bytes(sym_bytes), str_idx, 24))
        sections_meta.append((3, bytes(strtab), 0, 0))

    if dyn_list:
        dynstr = bytearray(b"\x00")
        dyn_bytes = bytearray(struct.pack(f"{endian}IBBHQQ", 0, 0, 0, 0, 0, 0))
        for name, shndx in dyn_list:
            name_off = len(dynstr)
            dynstr.extend(name.encode("utf-8") + b"\x00")
            dyn_bytes.extend(
                struct.pack(f"{endian}IBBHQQ", name_off, 0x12, 0, shndx, 0, 0)
            )
        dyn_idx = len(sections_meta)
        dynstr_idx = dyn_idx + 1
        sections_meta.append((elf_heap_audit.SHT_DYNSYM, bytes(dyn_bytes), dynstr_idx, 24))
        sections_meta.append((3, bytes(dynstr), 0, 0))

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
                f"{endian}IIQQQQIIQQ",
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
        ei_data,
        1,  # EV_CURRENT
        0,
        0,
    )
    ehdr = e_ident + struct.pack(
        f"{endian}HHIQQQIHHHHHH",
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
        len(sh_records),
        0,
    )
    return ehdr + bytes(payload) + bytes(shdrs)


class ElfHeapAuditChallengerProbes(unittest.TestCase):
    def test_e_shoff_out_of_bounds_fails_cleanly(self) -> None:
        base = bytearray(build_synthetic_elf64_endian("<", symtab_entries=[("main", 1)]))
        # Overwrite e_shoff (offset 40, uint64) with len(base) + 100 and UINT64_MAX
        for bad_shoff in (len(base) + 100, 0xFFFFFFFFFFFFFFFF):
            mutated = bytearray(base)
            struct.pack_into("<Q", mutated, 40, bad_shoff)
            report, code = elf_heap_audit.audit_elf64_bytes(bytes(mutated))
            self.assertEqual(code, 2)
            self.assertEqual(report["error"], "truncated_section_header_table")

    def test_e_shnum_0xffff_fails_cleanly_without_crash(self) -> None:
        base = bytearray(build_synthetic_elf64_endian("<", symtab_entries=[("main", 1)]))
        # e_shnum is at offset 60 (uint16)
        struct.pack_into("<H", base, 60, 0xFFFF)
        report, code = elf_heap_audit.audit_elf64_bytes(bytes(base))
        self.assertEqual(code, 2)
        self.assertEqual(report["error"], "truncated_section_header_table")

    def test_giant_and_overlapping_sh_size_handled_safely(self) -> None:
        base = bytearray(build_synthetic_elf64_endian("<", symtab_entries=[("main", 1)]))
        e_shoff = struct.unpack_from("<Q", base, 40)[0]
        # Section 1 is .symtab; sh_size is at +32 within Elf64_Shdr
        giant = bytearray(base)
        struct.pack_into("<Q", giant, e_shoff + 64 + 32, 0xFFFFFFFF00000000)
        report, code = elf_heap_audit.audit_elf64_bytes(bytes(giant))
        self.assertEqual(code, 2)
        self.assertEqual(report["error"], "truncated_symbol_section")

        # Overlapping sh_offset=0 with valid small sh_size=48 (points into ELF header, must not crash)
        overlap = bytearray(base)
        struct.pack_into("<Q", overlap, e_shoff + 64 + 24, 0)
        struct.pack_into("<Q", overlap, e_shoff + 64 + 32, 48)
        report_ov, code_ov = elf_heap_audit.audit_elf64_bytes(bytes(overlap))
        self.assertIn(code_ov, (0, 1, 2))
        self.assertIsInstance(report_ov, dict)

    def test_big_endian_elf64_clean_and_heap_tainted(self) -> None:
        clean_be = build_synthetic_elf64_endian(
            ">",
            symtab_entries=[("rt_step", 1)],
            dynsym_entries=[("clock_gettime", 0)],
            e_machine=0xB7,
        )
        rep_clean, code_clean = elf_heap_audit.audit_elf64_bytes(clean_be)
        self.assertEqual(code_clean, 0)
        self.assertEqual(rep_clean["endianness"], "big")
        self.assertEqual(rep_clean["status"], "pass")

        dirty_be = build_synthetic_elf64_endian(
            ">",
            symtab_entries=[("_ZdlPvSt11align_val_t", 1)],
            dynsym_entries=[("malloc@GLIBC_2.17", 0)],
        )
        rep_dirty, code_dirty = elf_heap_audit.audit_elf64_bytes(dirty_be)
        self.assertEqual(code_dirty, 1)
        self.assertEqual(rep_dirty["endianness"], "big")
        found = {v["base_symbol"] for v in rep_dirty["heap_violations"]}
        self.assertEqual(found, {"_ZdlPvSt11align_val_t", "malloc"})

    def test_versioned_symbols_and_stripped_headerless_elf64(self) -> None:
        versioned = build_synthetic_elf64_endian(
            "<",
            dynsym_entries=[("malloc@@GLIBC_2.2.5", 0), ("free@GLIBC_2.17", 0)],
        )
        rep, code = elf_heap_audit.audit_elf64_bytes(versioned)
        self.assertEqual(code, 1)
        self.assertEqual(
            {v["base_symbol"] for v in rep["heap_violations"]},
            {"malloc", "free"},
        )

        # Completely stripped ELF64 with e_shoff=0, e_shnum=0
        header_only = bytearray(build_synthetic_elf64_endian("<", symtab_entries=[]))[:64]
        struct.pack_into("<Q", header_only, 40, 0)  # e_shoff = 0
        struct.pack_into("<H", header_only, 60, 0)  # e_shnum = 0
        rep_s, code_s = elf_heap_audit.audit_elf64_bytes(bytes(header_only))
        self.assertEqual(code_s, 2)
        self.assertEqual(rep_s["error"], "stripped_no_symbols")

        rep_allow, code_allow = elf_heap_audit.audit_elf64_bytes(
            bytes(header_only), allow_stripped=True
        )
        self.assertEqual(code_allow, 0)
        self.assertTrue(rep_allow.get("stripped"))

    def test_invalid_sh_link_and_small_entsize_rejected(self) -> None:
        base = bytearray(build_synthetic_elf64_endian("<", symtab_entries=[("main", 1)]))
        e_shoff = struct.unpack_from("<Q", base, 40)[0]

        bad_link = bytearray(base)
        # sh_link is at offset +40 inside Elf64_Shdr
        struct.pack_into("<I", bad_link, e_shoff + 64 + 40, 99)
        rep_link, code_link = elf_heap_audit.audit_elf64_bytes(bytes(bad_link))
        self.assertEqual(code_link, 2)
        self.assertEqual(rep_link["error"], "invalid_strtab_link")

        bad_entsize = bytearray(base)
        # sh_entsize is at offset +56 inside Elf64_Shdr
        struct.pack_into("<Q", bad_entsize, e_shoff + 64 + 56, 8)
        rep_ent, code_ent = elf_heap_audit.audit_elf64_bytes(bytes(bad_entsize))
        self.assertEqual(code_ent, 2)
        self.assertEqual(rep_ent["error"], "invalid_symbol_entry_size")


if __name__ == "__main__":
    unittest.main()
