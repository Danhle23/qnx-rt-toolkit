# qnx-rt-toolkit

Developer tooling and a standalone QNX 8.0 real-time C++17 codelab built for teams developing on macOS ARM64 and Linux hosts targeting QNX Neutrino 8.0 (`aarch64le`) on QEMU or hardware boards.

Author: Lê Thành Danh (`danhle2305@gmail.com`, GitHub `https://github.com/Danhle23`)

## What is inside

1. **Zero-heap C++17 jitter and latency analyzer** (`cpp/include/qnx_rt/jitter_analyzer.hpp`, `cpp/src/jitter_analyzer.cpp`)
   - Header-only core using fixed `std::array` ring buffers and a 32-bucket log2 latency histogram.
   - Zero dynamic allocation (`new`, `delete`, `malloc`, `free`, or allocating STL containers) and no `<iostream>`.
   - Overflow-safe `ClockCycles()` conversion on QNX (`__QNXNTO__`) via quotient/remainder nanosecond scaling, with `clock_gettime(CLOCK_MONOTONIC, ...)` on POSIX hosts.
   - Unsigned clamped subtraction before signed conversion so negative excursions and non-monotonic timestamps never trigger undefined behavior.
   - `qnx_rt_jitter` CLI supporting live periodic loops (`clock_nanosleep` on QNX/Linux, `nanosleep` on macOS) and offline CSV timestamp replay with `--json` output.

2. **Pure-stdlib Python host, ELF64, and QEMU tools** (`python/qnx_rt_toolkit/`)
   - `elf_heap_audit.py`: Parses ELF64 `.symtab` and `.dynsym` sections directly via `struct`, separates `SHN_UNDEF` imports from defined symbols, fails on stripped binaries unless `--allow-stripped` is passed, rejects dynamic allocator symbols (`malloc`, `free`, `_Znwm`, `_ZdlPv`, and aligned variants), and flags blocking synchronization calls under `--strict-rt`.
   - `qnx_host_check.py`: Verifies host compilers (`clang++`/`g++`), `cmake`, `python3`, `ssh`, `scp`, `qemu-system-aarch64`, and QNX SDP environment variables (`QNX_HOST`, `QNX_TARGET`, `libc.so`, `sys/neutrino.h`), reporting `QNX_FULL_READY`, `HOST_VERIFICATION_READY`, or `MISSING_HOST_TOOLS`.
   - `qemu_aarch64_flow.py`: Generates validated `qemu-system-aarch64` commands with host-aware accelerator selection (`hvf` on macOS Apple Silicon, `tcg` on Linux/x86_64), SSH port validation (`1..65535`), `--dry-run` inspection, and `parse_serial_report()` for JSON or key-value serial output.

3. **Build, cross-compilation, and codelab**
   - `CMakeLists.txt` and `cmake/qnx-aarch64le.cmake` for host builds and QNX 8.0 `aarch64le` cross-compilation (`qcc -Vgcc_ntoaarch64le`).
   - `CODELAB_QNX8_ZERO_HEAP.md`: Step-by-step codelab walking through host checks, zero-heap C++17 design, static ELF64 verification, QNX cross-compilation, and CI gating.

## Quick start on macOS or Linux

Check host tool readiness:

```bash
PYTHONPATH=python python3 -m qnx_rt_toolkit.qnx_host_check
```

Compile and run the C++17 unit tests under UndefinedBehaviorSanitizer:

```bash
clang++ -std=c++17 -Wall -Wextra -Wconversion -Wshadow -Werror -fsanitize=undefined \
  -Icpp/include cpp/tests/test_jitter_analyzer.cpp -o /tmp/qnx_jitter_tests
/tmp/qnx_jitter_tests
```

Build with CMake and run CTest:

```bash
cmake -S . -B build
cmake --build build
ctest --test-dir build --output-on-failure
```

Run a 50-iteration periodic measurement with JSON output:

```bash
./build/qnx_rt_jitter --period-us 100 --iterations 50 --deadline-us 500 --json
```

Run the Python unit test suite:

```bash
PYTHONPATH=python python3 -m unittest discover -s python/tests -p "test_*.py" -v
```

## Auditing an ELF64 binary for heap symbols

On Linux (or with a QNX `aarch64le` cross-compiler), compile without sanitizers and audit the ELF64 object or executable:

```bash
clang++ -std=c++17 -O2 -fno-exceptions -fno-rtti -Wall -Wextra -Wconversion -Wshadow -Werror \
  -c cpp/src/jitter_analyzer.cpp -Icpp/include -o /tmp/jitter_cli.o
PYTHONPATH=python python3 -m qnx_rt_toolkit.elf_heap_audit /tmp/jitter_cli.o --json
```

Exit codes: `0` when symbols are present and zero heap violations are found, `1` when forbidden heap or strict-RT blocking symbols appear, and `2` on invalid ELF64 inputs or stripped binaries (unless `--allow-stripped` is passed).

## Cross-compiling and booting QNX 8.0 on QEMU aarch64

With QNX 8.0 SDP sourced (`source ~/qnx800/qnxsdp-env.sh`):

```bash
cmake -S . -B build-qnx -DCMAKE_TOOLCHAIN_FILE=cmake/qnx-aarch64le.cmake
cmake --build build-qnx
PYTHONPATH=python python3 -m qnx_rt_toolkit.elf_heap_audit build-qnx/qnx_rt_jitter --json
```

Preview or launch the `qemu-system-aarch64` command:

```bash
PYTHONPATH=python python3 -m qnx_rt_toolkit.qemu_aarch64_flow \
  --ifs /path/to/qnx8-aarch64le.ifs --accel auto --dry-run --json
```

## Repository layout

```text
qnx-rt-toolkit/
├── .github/workflows/ci.yml
├── CMakeLists.txt
├── LICENSE
├── README.md
├── CODELAB_QNX8_ZERO_HEAP.md
├── DEVPOST_SUBMISSION.md
├── screencast_script.md
├── cmake/
│   └── qnx-aarch64le.cmake
├── cpp/
│   ├── include/qnx_rt/jitter_analyzer.hpp
│   ├── src/jitter_analyzer.cpp
│   └── tests/test_jitter_analyzer.cpp
└── python/
    ├── qnx_rt_toolkit/
    │   ├── __init__.py
    │   ├── elf_heap_audit.py
    │   ├── qnx_host_check.py
    │   └── qemu_aarch64_flow.py
    └── tests/
        └── test_qnx_rt_toolkit.py
```

## License

MIT License (2026 Lê Thành Danh). See [LICENSE](LICENSE).
