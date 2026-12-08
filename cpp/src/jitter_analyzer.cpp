#include "qnx_rt/jitter_analyzer.hpp"

#include <cerrno>
#include <cinttypes>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <time.h>

namespace {

bool parse_u64_arg(const char* text, uint64_t min_val, uint64_t max_val, uint64_t* out_val) noexcept {
    if (text == nullptr || *text == '\0' || text[0] == '-') {
        return false;
    }
    errno = 0;
    char* end_ptr = nullptr;
    const unsigned long long parsed = std::strtoull(text, &end_ptr, 10);
    if (errno != 0 || end_ptr == text || *end_ptr != '\0') {
        return false;
    }
    const uint64_t val = static_cast<uint64_t>(parsed);
    if (val < min_val || val > max_val) {
        return false;
    }
    *out_val = val;
    return true;
}

void print_usage(const char* prog) noexcept {
    std::printf(
        "Usage: %s [--period-us N] [--iterations N] [--deadline-us N] "
        "[--spike-us N] [--csv PATH] [--json]\n",
        prog);
}

bool sleep_until_ns(uint64_t target_ns, uint64_t period_ns) noexcept {
#if defined(__QNXNTO__) || defined(__linux__)
    (void)period_ns;
    struct timespec abs_ts {};
    abs_ts.tv_sec = static_cast<time_t>(target_ns / 1000000000ULL);
    abs_ts.tv_nsec = static_cast<long>(target_ns % 1000000000ULL);
    while (true) {
        const int rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &abs_ts, nullptr);
        if (rc == 0) {
            return true;
        }
        if (rc != EINTR) {
            return false;
        }
    }
#else
    const uint64_t now = qnx_rt::monotonic_now_ns();
    uint64_t wait_ns = (target_ns > now) ? (target_ns - now) : 0ULL;
    if (wait_ns > period_ns) {
        wait_ns = period_ns;
    }
    if (wait_ns == 0ULL) {
        return true;
    }
    struct timespec req {};
    struct timespec rem {};
    req.tv_sec = static_cast<time_t>(wait_ns / 1000000000ULL);
    req.tv_nsec = static_cast<long>(wait_ns % 1000000000ULL);
    while (nanosleep(&req, &rem) == -1) {
        if (errno != EINTR) {
            return false;
        }
        req = rem;
    }
    return true;
#endif
}

bool replay_csv_file(const char* path, qnx_rt::JitterAnalyzer<1024U, 32U>* analyzer) noexcept {
    std::FILE* fp = std::fopen(path, "r");
    if (fp == nullptr) {
        std::fprintf(stderr, "Error: failed to open CSV trace '%s'\n", path);
        return false;
    }
    char line[256];
    bool any_valid = false;
    while (std::fgets(line, static_cast<int>(sizeof(line)), fp) != nullptr) {
        const char* p = line;
        while (*p == ' ' || *p == '\t') {
            ++p;
        }
        if (*p == '\0' || *p == '\n' || *p == '\r' || *p == '#') {
            continue;
        }
        if (*p < '0' || *p > '9') {
            continue;
        }
        errno = 0;
        char* end_ptr = nullptr;
        const unsigned long long ts_ns = std::strtoull(p, &end_ptr, 10);
        if (errno == 0 && end_ptr != p &&
            (*end_ptr == '\0' || *end_ptr == ',' || *end_ptr == '\n' ||
             *end_ptr == '\r' || *end_ptr == ' ' || *end_ptr == '\t')) {
            analyzer->record_timestamp(static_cast<uint64_t>(ts_ns));
            any_valid = true;
        }
    }
    std::fclose(fp);
    if (!any_valid) {
        std::fprintf(stderr, "Error: no numeric timestamps found in '%s'\n", path);
        return false;
    }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    uint64_t period_us = 1000ULL;
    uint64_t iterations = 200ULL;
    uint64_t deadline_us = 1500ULL;
    uint64_t spike_us = 250ULL;
    const char* csv_path = nullptr;
    bool json_output = false;

    for (int i = 1; i < argc; ++i) {
        const char* arg = argv[i];
        if (std::strcmp(arg, "--help") == 0 || std::strcmp(arg, "-h") == 0) {
            print_usage(argv[0]);
            return 0;
        } else if (std::strcmp(arg, "--json") == 0) {
            json_output = true;
        } else if (std::strcmp(arg, "--period-us") == 0 && i + 1 < argc) {
            if (!parse_u64_arg(argv[++i], 1ULL, 10000000ULL, &period_us)) {
                std::fprintf(stderr, "Invalid --period-us value\n");
                return 2;
            }
        } else if (std::strcmp(arg, "--iterations") == 0 && i + 1 < argc) {
            if (!parse_u64_arg(argv[++i], 2ULL, 1000000ULL, &iterations)) {
                std::fprintf(stderr, "Invalid --iterations value\n");
                return 2;
            }
        } else if (std::strcmp(arg, "--deadline-us") == 0 && i + 1 < argc) {
            if (!parse_u64_arg(argv[++i], 1ULL, 60000000ULL, &deadline_us)) {
                std::fprintf(stderr, "Invalid --deadline-us value\n");
                return 2;
            }
        } else if (std::strcmp(arg, "--spike-us") == 0 && i + 1 < argc) {
            if (!parse_u64_arg(argv[++i], 0ULL, 60000000ULL, &spike_us)) {
                std::fprintf(stderr, "Invalid --spike-us value\n");
                return 2;
            }
        } else if (std::strcmp(arg, "--csv") == 0 && i + 1 < argc) {
            csv_path = argv[++i];
        } else {
            std::fprintf(stderr, "Unknown or incomplete argument: %s\n", arg);
            print_usage(argv[0]);
            return 2;
        }
    }

    qnx_rt::JitterConfig cfg{};
    cfg.expected_period_ns = period_us * 1000ULL;
    cfg.deadline_ns = deadline_us * 1000ULL;
    cfg.spike_threshold_ns = spike_us * 1000ULL;

    qnx_rt::JitterAnalyzer<1024U, 32U> analyzer;
    if (!analyzer.init(cfg)) {
        std::fprintf(stderr, "Failed to initialize JitterAnalyzer\n");
        return 2;
    }

    if (csv_path != nullptr) {
        if (!replay_csv_file(csv_path, &analyzer)) {
            return 2;
        }
    } else {
        uint64_t next_target_ns = qnx_rt::monotonic_now_ns();
        analyzer.record_timestamp(next_target_ns);
        for (uint64_t iter = 1ULL; iter < iterations; ++iter) {
            next_target_ns += cfg.expected_period_ns;
            if (!sleep_until_ns(next_target_ns, cfg.expected_period_ns)) {
                std::fprintf(stderr, "Sleep primitive failed at iteration %" PRIu64 "\n", iter);
                return 1;
            }
            const uint64_t wake_ns = qnx_rt::monotonic_now_ns();
            analyzer.record_timestamp(wake_ns);
        }
    }

    if (json_output) {
        char json_buf[1024];
        const std::size_t len = analyzer.format_json(json_buf, sizeof(json_buf));
        if (len == 0U) {
            std::fprintf(stderr, "Failed to format JSON summary\n");
            return 1;
        }
        std::printf("%s\n", json_buf);
    } else {
        const qnx_rt::JitterStats s = analyzer.summarize();
        std::printf(
            "samples=%" PRIu64 " intervals=%" PRIu64 " expected_ns=%" PRIu64
            " min_ns=%" PRIu64 " max_ns=%" PRIu64 " mean_ns=%" PRIu64
            " max_pos_jitter_ns=%" PRId64 " max_neg_jitter_ns=%" PRId64
            " max_abs_jitter_ns=%" PRIu64 " p50_ns=%" PRIu64
            " p95_ns=%" PRIu64 " p99_ns=%" PRIu64
            " deadline_misses=%" PRIu64 " spikes=%" PRIu64
            " non_monotonic=%" PRIu64 "\n",
            s.sample_count,
            s.interval_count,
            cfg.expected_period_ns,
            s.min_period_ns,
            s.max_period_ns,
            s.mean_period_ns,
            s.max_positive_jitter_ns,
            s.max_negative_jitter_ns,
            s.max_abs_jitter_ns,
            s.p50_jitter_ns,
            s.p95_jitter_ns,
            s.p99_jitter_ns,
            s.deadline_misses,
            s.spike_count,
            s.non_monotonic_anomalies);
    }

    return 0;
}
