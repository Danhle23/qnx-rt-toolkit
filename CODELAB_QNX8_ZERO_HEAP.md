# Zero-heap real-time C++17 on QNX Neutrino 8.0

Control loops on QNX Neutrino 8.0 run inside threads whose stack sizes sit between 8 KB and 64 KB, and whose timing budgets cannot tolerate allocator locks or page faults after initialization. This codelab walks through building a deterministic jitter analyzer in C++17, verifying its behavior on macOS or Linux, auditing the compiled ELF64 symbols statically without QNX hardware on your desk, and cross-compiling for `aarch64le` on QEMU.

Every command and code excerpt below maps directly to the files in `qnx-rt-toolkit`.

## Prerequisites and host check

You need a C++17 compiler (`clang++` or `g++`), `cmake`, and `python3` on macOS or Linux. When you are ready to build `aarch64le` binaries and boot a QNX image, you also need QNX Software Development Platform 8.0 and `qemu-system-aarch64`.

Run the host check script from the repository root:

```bash
PYTHONPATH=python python3 -m qnx_rt_toolkit.qnx_host_check
```

On a macOS ARM64 workstation without QNX SDP sourced, the tool reports `HOST_VERIFICATION_READY` and lists the compilers, `cmake`, `ssh`, and `scp` paths found on `PATH`. Once you source `qnxsdp-env.sh` and install `qemu-system-aarch64`, the same check validates `$QNX_HOST/usr/bin/qcc`, `$QNX_TARGET/aarch64le/lib/libc.so`, and `$QNX_TARGET/usr/include/sys/neutrino.h`, switching the status to `QNX_FULL_READY`.

## Step 1: Avoid ClockCycles multiplication overflow

On QNX Neutrino (`__QNXNTO__`), `ClockCycles()` returns a 64-bit hardware tick count from the CPU counter, and `SYSPAGE_ENTRY(qtime)->cycles_per_sec` gives the counter frequency. Multiplying `cycles * 1000000000ULL` directly before dividing by `cycles_per_sec` overflows `uint64_t` once `cycles` exceeds `1.844e10` ticks. On a 1 GHz counter that wrap happens in 18.4 seconds, corrupting interval measurements mid-run.

Splitting `cycles` into whole seconds and a remainder keeps the intermediate product bounded:

```cpp
const uint64_t cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
const uint64_t cycles = ClockCycles();
const uint64_t sec = cycles / cps;
const uint64_t rem = cycles % cps;
const unsigned __int128 scaled =
    (static_cast<unsigned __int128>(rem) * 1000000000ULL) / cps;
return sec * 1000000000ULL + static_cast<uint64_t>(scaled);
```

On macOS and Linux hosts, `monotonic_now_ns()` falls back to `clock_gettime(CLOCK_MONOTONIC, &ts)`. Keeping both clocks behind one inline function lets the exact same header-only analyzer run in unit tests on your laptop and inside a QNX target thread.

## Step 2: Keep memory fixed and arithmetic safe

Allocating a `std::vector` or formatting with `<iostream>` pulls in `malloc`, `free`, `_Znwm`, and locale state. Inside `cpp/include/qnx_rt/jitter_analyzer.hpp`, `JitterAnalyzer<Capacity, NumBuckets>` stores everything inside two fixed arrays:

- `std::array<uint64_t, Capacity> jitter_ring_{}` for the sliding window of absolute jitter values (default `Capacity = 1024`, enforced by `static_assert(Capacity >= 2 && Capacity <= 4096)`).
- `std::array<uint32_t, NumBuckets> histogram_{}` for 32 power-of-two latency buckets.

When `summarize()` computes P50, P95, and P99 percentiles, it copies the active window into a local `std::array<uint64_t, Capacity>` on the stack (`<= 32 KB` at the upper bound, `8 KB` at the default capacity) and sorts it in place with a bounded heapsort. Zero heap allocations occur during recording, summarization, or JSON formatting via `std::snprintf`.

Three subtle bugs often slip into periodic jitter trackers:

1. **Unsigned underflow on clock jumps.** If `timestamp_ns < prev_timestamp_ns`, subtracting directly produces a huge wrapped `uint64_t`. `record_timestamp()` checks monotonicity before subtracting, increments `non_monotonic_anomalies`, and returns `false` without corrupting `prev_timestamp_ns`.
2. **Signed overflow and `INT64_MIN` negation.** Computing `static_cast<int64_t>(delta_ns) - static_cast<int64_t>(expected_period_ns)` triggers signed overflow when values exceed `INT64_MAX`. Instead, branch on `delta_ns >= expected_period_ns`, subtract in `uint64_t`, clamp to `INT64_MAX`, and negate `-static_cast<int64_t>(clamped)` for early wakeups.
3. **Mean accumulator overflow.** Summing millions of nanosecond periods in a single `uint64_t` can wrap on long soak tests. Maintaining a two-word 128-bit sum (`period_sum_hi_`, `period_sum_lo_`) prevents wraparound while staying free of floating-point state.

## Step 3: Build and run under sanitizers

Compile the standalone unit tests and the CLI with strict warnings and UndefinedBehaviorSanitizer on macOS:

```bash
clang++ -std=c++17 -Wall -Wextra -Wconversion -Wshadow -Werror -fsanitize=undefined \
  -Icpp/include cpp/tests/test_jitter_analyzer.cpp -o /tmp/qnx_jitter_tests
/tmp/qnx_jitter_tests
```

On Linux, enable both AddressSanitizer and UndefinedBehaviorSanitizer (`-fsanitize=address,undefined`). To run the CMake build and CTest suite:

```bash
cmake -S . -B build
cmake --build build
ctest --test-dir build --output-on-failure
./build/qnx_rt_jitter --period-us 100 --iterations 50 --deadline-us 500 --json
```

The CLI uses `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, ...)` on QNX and Linux so wakeups track an absolute schedule without cumulative drift, and falls back to relative `nanosleep` on macOS. You can also pass `--csv trace.csv` to replay recorded nanosecond timestamps offline.

## Step 4: Audit ELF64 binaries for hidden heap calls

Passing unit tests does not guarantee that a header, standard library helper, or exception path stayed free of dynamic allocation. In `python/qnx_rt_toolkit/elf_heap_audit.py`, a pure standard-library ELF64 parser reads the ELF header, section header table, `.symtab`, and `.dynsym` directly with `struct.unpack_from`.

Build a release object file without sanitizers (sanitizers inject runtime allocator hooks) and run the audit:

```bash
clang++ -std=c++17 -O2 -fno-exceptions -fno-rtti -Wall -Wextra -Wconversion -Wshadow -Werror \
  -c cpp/src/jitter_analyzer.cpp -Icpp/include -o /tmp/jitter_cli.o
PYTHONPATH=python python3 -m qnx_rt_toolkit.elf_heap_audit /tmp/jitter_cli.o --json
```

Notice two safeguards in the auditor:

1. **Stripped binaries fail by default.** If an ELF64 binary has zero symbols in both `.symtab` and `.dynsym`, auditing it silently as clean would mask allocator calls. `elf_heap_audit.py` exits with code `2` and `"error": "stripped_no_symbols"` unless you pass `--allow-stripped`.
2. **Versioned imports and blocking sync.** Symbol suffixes such as `malloc@GLIBC_2.17` are stripped to `malloc` before matching, `st_shndx == 0` separates undefined imports from defined symbols, and `--strict-rt` checks for blocking calls (`pthread_mutex_lock`, `pthread_mutex_init`) plus sleep warnings.

## Step 5: Cross-compile for QNX 8.0 and launch QEMU

After installing and sourcing QNX SDP 8.0 (`source ~/qnx800/qnxsdp-env.sh`), point CMake at `cmake/qnx-aarch64le.cmake`:

```bash
cmake -S . -B build-qnx -DCMAKE_TOOLCHAIN_FILE=cmake/qnx-aarch64le.cmake
cmake --build build-qnx
PYTHONPATH=python python3 -m qnx_rt_toolkit.elf_heap_audit build-qnx/qnx_rt_jitter --json
```

The toolchain file configures `qcc` / `Q++` with target `gcc_ntoaarch64le` and sets `CMAKE_SYSROOT` to `$ENV{QNX_TARGET}`.

Next, preview the QEMU boot command for your QNX IFS image:

```bash
PYTHONPATH=python python3 -m qnx_rt_toolkit.qemu_aarch64_flow \
  --ifs /path/to/qnx8-aarch64le.ifs --accel auto --ssh-port 2222 --dry-run --json
```

When `--accel auto` runs on Apple Silicon macOS, `qemu_aarch64_flow.py` selects `-accel hvf`; on Linux and non-ARM64 hosts it selects `-accel tcg` so the command never fails due to a macOS-only flag on CI runners. Omit `--dry-run` once your `.ifs` image is on disk to boot QEMU with VirtIO networking forwarding host port `2222` to guest SSH port `22`. Inside the guest, copy `build-qnx/qnx_rt_jitter` via `scp -P 2222`, run it over serial or SSH, and feed captured serial output into `parse_serial_report()` to extract structured jitter metrics.

## Step 6: Automate checks in GitHub Actions

The workflow in `.github/workflows/ci.yml` ties every check together on every push:

1. Builds and executes `test_jitter_analyzer.cpp` and `qnx_rt_jitter` under `-fsanitize=address,undefined` on Ubuntu and `-fsanitize=undefined` on macOS.
2. Compiles `jitter_analyzer.cpp` with `-O2 -fno-exceptions -fno-rtti` and runs `elf_heap_audit` on the resulting ELF64 object.
3. Builds and runs the CMake targets via `ctest --output-on-failure`.
4. Runs the Python `unittest` suite covering synthetic `EM_AARCH64` ELF64 files, stripped binaries, host checks, QEMU command generation, and serial report parsing.
