# Devpost submission: qnx-rt-toolkit

- **Project name:** qnx-rt-toolkit
- **Author:** Lê Thành Danh (`danhle2305@gmail.com`, GitHub `https://github.com/Danhle23`, Portfolio `https://danhle23.github.io`)
- **Target tracks:** Developer Tooling & Host Tools; Best Codelab / Tutorial
- **License:** MIT (2026 Lê Thành Danh)

## Elevator pitch

A zero-heap C++17 real-time jitter analyzer, pure-Python ELF64 static allocator auditor, host readiness checker, and QEMU `aarch64` workflow paired with a step-by-step QNX 8.0 engineering codelab.

## Inspiration

Developers building QNX Neutrino 8.0 applications on macOS or Linux often hit two bottlenecks before their code ever reaches target hardware: hidden dynamic allocations introduced through C++ standard headers or compiler flags, and fragmented host/QEMU launch scripts that break across Apple Silicon and Linux environments. I built `qnx-rt-toolkit` so students and embedded engineers can verify real-time C++17 timing code and audit ELF64 binaries directly on their host machine, then cross-compile and boot QNX 8.0 on QEMU `aarch64` with one consistent toolchain.

## What it does

1. **Zero-heap C++17 jitter and latency analyzer (`jitter_analyzer.hpp`, `jitter_analyzer.cpp`):**
   - Header-only core using fixed `std::array` ring buffers and a 32-bucket log2 latency histogram, keeping `summarize()` stack usage under 32 KB (8 KB at default `Capacity = 1024`) to fit QNX real-time thread stacks.
   - Uses `ClockCycles()` and `SYSPAGE_ENTRY(qtime)->cycles_per_sec` on `__QNXNTO__` with quotient/remainder scaling to prevent the 18-second `uint64_t` multiplication overflow, and `clock_gettime(CLOCK_MONOTONIC, ...)` on POSIX hosts.
   - Computes nearest-rank P50, P95, and P99 latencies via an in-place stack heapsort, tracks deadline misses and spike counts, rejects non-monotonic timestamps safely, and formats bounded JSON via `snprintf`.
2. **ELF64 static heap and RT symbol auditor (`elf_heap_audit.py`):**
   - Pure standard-library parser inspecting ELF64 `.symtab` and `.dynsym` sections via `struct`.
   - Separates `SHN_UNDEF` imports from defined symbols, strips symbol version tags (`malloc@GLIBC_2.17`), flags dynamic allocator symbols (`malloc`, `free`, `calloc`, `realloc`, `_Znwm`, `_ZdlPv`, and aligned variants), optionally checks blocking synchronization calls (`--strict-rt`), and refuses silent passes on stripped binaries unless `--allow-stripped` is specified.
3. **Host readiness and QEMU `aarch64` workflow (`qnx_host_check.py`, `qemu_aarch64_flow.py`, `cmake/qnx-aarch64le.cmake`):**
   - Inspects host compilers, CMake, SSH, QEMU, and QNX SDP environment variables (`QNX_HOST`, `QNX_TARGET`, `libc.so`, `sys/neutrino.h`), reporting `QNX_FULL_READY`, `HOST_VERIFICATION_READY`, or `MISSING_HOST_TOOLS`.
   - Builds validated `qemu-system-aarch64` launch commands with host-aware accelerator defaults (`hvf` on Apple Silicon macOS, `tcg` on Linux/x86_64), SSH port forwarding checks, `--dry-run` previews, and `parse_serial_report()` for JSON or key-value telemetry captured from serial logs.
4. **Independent QNX 8.0 Codelab (`CODELAB_QNX8_ZERO_HEAP.md`):**
   - Six-step practitioner guide covering host verification, `ClockCycles()` overflow prevention, safe unsigned-to-signed jitter arithmetic, sanitizer testing, static ELF64 auditing, QNX `aarch64le` cross-compilation, and GitHub Actions CI gating.

## How we built it

The C++17 core avoids `<iostream>` and all heap-backed containers so release objects compile cleanly with `-fno-exceptions -fno-rtti`. Unit tests compile and pass under `-Wall -Wextra -Wconversion -Wshadow -Werror -fsanitize=undefined` locally on macOS ARM64 and under `-fsanitize=address,undefined` on Linux GitHub Actions CI. All Python tooling uses only the Python 3 standard library (`struct`, `pathlib`, `argparse`, `json`, `shutil`, `subprocess`) and is verified against synthetic `EM_AARCH64` ELF64 binaries, truncated inputs, Mach-O negative cases, temporary QNX SDP trees, and serial log fixtures.

## Challenges we ran into

- **Avoiding signed and unsigned overflow traps:** Computing signed early/late jitter naively on `uint64_t` timestamps either wraps on non-monotonic steps or triggers signed-integer-overflow undefined behavior when deltas exceed `INT64_MAX`. Branching on `delta_ns >= expected_period_ns` in unsigned arithmetic first and clamping before negation resolved both cases under UBSan.
- **Preventing silent false negatives on stripped ELF binaries:** An initial symbol pass over an empty `.symtab` would report zero violations. Requiring explicit `--allow-stripped` and returning exit code `2` with `stripped_no_symbols` makes CI gates trustworthy.
- **Cross-host QEMU flags:** Hardcoding `-accel hvf` breaks Linux hosts and CI runners. Resolving `auto` from `platform.system()` and `platform.machine()` keeps `--accel auto` portable across macOS Apple Silicon and Linux.

## What is next

Adding trace-capture integration with QNX `tracelogger` event streams and exporting flamegraph-ready latency histograms from captured serial logs.

## Built with

C++17, QNX Neutrino 8.0 SDP (`qcc`, `aarch64le`), CMake, CTest, Python 3, QEMU `aarch64`, Clang ASan/UBSan, GitHub Actions.
