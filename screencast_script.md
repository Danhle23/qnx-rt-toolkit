# Screencast script: qnx-rt-toolkit

Duration: 2 minutes 30 seconds
Format: Screen capture with text captions and AI voiceover (no webcam, no live microphone speech)

## 0:00 - 0:25 | Host readiness and project layout

On screen: Terminal in `qnx-rt-toolkit/` showing the repository tree, then running `PYTHONPATH=python python3 -m qnx_rt_toolkit.qnx_host_check`.

Narration: QNX 8.0 real-time threads require deterministic timing and zero unexpected heap allocations. Here is `qnx-rt-toolkit`, a host verification suite, zero-heap C++17 jitter analyzer, ELF64 static auditor, and QNX 8.0 `aarch64` codelab built to run on macOS ARM64 and Linux. First, `qnx_host_check` inspects local compilers, CMake, QEMU, and QNX SDP variables, reporting whether the workstation is ready for host verification or full cross-compilation.

## 0:25 - 1:05 | Zero-heap C++17 jitter analyzer and sanitizer tests

On screen: Split editor showing `cpp/include/qnx_rt/jitter_analyzer.hpp` (`ClockCycles()` quotient/remainder conversion, fixed `std::array` ring buffer, and UBSan-safe jitter math), followed by terminal compiling and running `test_jitter_analyzer.cpp` with `-fsanitize=undefined` and running `ctest --test-dir /tmp/qnx_rt_build --output-on-failure`.

Narration: Inside `jitter_analyzer.hpp`, `ClockCycles()` scales ticks using quotient and remainder arithmetic so 64-bit multiplication never wraps after 18 seconds. Samples stay in a fixed `std::array` ring buffer and a 32-bucket log2 histogram, keeping `summarize()` within a bounded stack frame for QNX threads. Running the unit suite under UndefinedBehaviorSanitizer and CTest verifies non-monotonic timestamp rejection, exact nearest-rank P50, P95, and P99 percentiles, and overflow clamping.

## 1:05 - 1:35 | Live CLI telemetry and ELF64 heap audit

On screen: Terminal running `./qnx_rt_jitter --period-us 100 --iterations 50 --deadline-us 500 --json`, then running `PYTHONPATH=python python3 -m qnx_rt_toolkit.elf_heap_audit` against a compiled ELF64 object and showing the unit test output in `test_qnx_rt_toolkit.py`.

Narration: The `qnx_rt_jitter` CLI executes periodic wakeups with `clock_nanosleep` on QNX and Linux or `nanosleep` on macOS, emitting structured JSON metrics. To prove no hidden allocator slipped into the compiled binary, `elf_heap_audit.py` parses ELF64 `.symtab` and `.dynsym` sections directly in pure Python, separates undefined imports from defined symbols, rejects stripped binaries unless explicitly allowed, and flags `malloc`, `free`, `_Znwm`, or blocking mutex calls under `--strict-rt`.

## 1:35 - 2:10 | QNX aarch64 cross-compile and QEMU workflow

On screen: Editor showing `cmake/qnx-aarch64le.cmake`, then terminal running `PYTHONPATH=python python3 -m qnx_rt_toolkit.qemu_aarch64_flow --ifs /tmp/qnx8-aarch64le.ifs --accel auto --dry-run --json`.

Narration: When QNX 8.0 SDP is sourced, `cmake/qnx-aarch64le.cmake` targets `qcc -Vgcc_ntoaarch64le`. `qemu_aarch64_flow.py` constructs the `qemu-system-aarch64` command with host-aware acceleration, picking `hvf` on Apple Silicon macOS and `tcg` on Linux, configuring SSH port forwarding, and parsing JSON or key-value jitter summaries from serial logs.

## 2:10 - 2:30 | Codelab and CI gate

On screen: Scrolling through `CODELAB_QNX8_ZERO_HEAP.md` and `.github/workflows/ci.yml`.

Narration: `CODELAB_QNX8_ZERO_HEAP.md` documents each step from host setup to CI gating, and GitHub Actions automates ASan, UBSan, CMake, ELF64 symbol audits, and Python tests on every commit. Thank you for watching.
