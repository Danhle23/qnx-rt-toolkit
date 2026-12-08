#include "qnx_rt/jitter_analyzer.hpp"

#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace {

int g_failures = 0;

#define CHECK(cond)                                                               \
    do {                                                                          \
        if (!(cond)) {                                                            \
            std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);  \
            ++g_failures;                                                         \
        }                                                                         \
    } while (false)

void test_init_validation() {
    qnx_rt::JitterAnalyzer<16U, 32U> a;
    CHECK(!a.initialized());
    CHECK(!a.record_timestamp(1000ULL));

    qnx_rt::JitterConfig bad_period{0ULL, 1000ULL, 100ULL};
    CHECK(!a.init(bad_period));
    CHECK(!a.initialized());

    qnx_rt::JitterConfig bad_deadline{1000ULL, 0ULL, 100ULL};
    CHECK(!a.init(bad_deadline));
    CHECK(!a.initialized());

    qnx_rt::JitterConfig ok{1000000ULL, 1500000ULL, 250000ULL};
    CHECK(a.init(ok));
    CHECK(a.initialized());

    const qnx_rt::JitterStats empty = a.summarize();
    CHECK(empty.sample_count == 0ULL);
    CHECK(empty.interval_count == 0ULL);
    CHECK(empty.min_period_ns == 0ULL);
    CHECK(empty.max_abs_jitter_ns == 0ULL);
}

void test_basic_jitter_and_anomalies() {
    qnx_rt::JitterAnalyzer<64U, 32U> a;
    CHECK(a.init({1000000ULL, 1200000ULL, 150000ULL}));

    // Sample 0: baseline
    CHECK(a.record_timestamp(10000000ULL));
    // Interval 1: delta = 1,000,000 (jitter 0)
    CHECK(a.record_timestamp(11000000ULL));
    // Interval 2: delta = 900,000 (negative jitter -100,000)
    CHECK(a.record_timestamp(11900000ULL));
    // Non-monotonic timestamp: must reject and keep prev=11,900,000
    CHECK(!a.record_timestamp(11899999ULL));
    // Interval 3: delta = 1,300,000 (positive jitter +300,000, spike + deadline miss)
    CHECK(a.record_timestamp(13200000ULL));

    const qnx_rt::JitterStats s = a.summarize();
    CHECK(s.sample_count == 5ULL);
    CHECK(s.interval_count == 3ULL);
    CHECK(s.non_monotonic_anomalies == 1ULL);
    CHECK(s.min_period_ns == 900000ULL);
    CHECK(s.max_period_ns == 1300000ULL);
    CHECK(s.mean_period_ns == 1066666ULL);
    CHECK(s.max_positive_jitter_ns == 300000LL);
    CHECK(s.max_negative_jitter_ns == -100000LL);
    CHECK(s.max_abs_jitter_ns == 300000ULL);
    CHECK(s.deadline_misses == 1ULL);
    CHECK(s.spike_count == 1ULL);
    CHECK(s.p50_jitter_ns == 100000ULL);
    CHECK(s.p95_jitter_ns == 300000ULL);
    CHECK(s.p99_jitter_ns == 300000ULL);
}

void test_percentiles_exact_100() {
    qnx_rt::JitterAnalyzer<256U, 32U> a;
    CHECK(a.init({1000ULL, 2000ULL, 50ULL}));

    uint64_t t = 1000000ULL;
    CHECK(a.record_timestamp(t));
    // Push 100 intervals with abs jitter 100..1 descending so sort order is verified
    for (uint64_t j = 100ULL; j >= 1ULL; --j) {
        t += (1000ULL + j);
        CHECK(a.record_timestamp(t));
    }

    const qnx_rt::JitterStats s = a.summarize();
    CHECK(s.interval_count == 100ULL);
    CHECK(s.p50_jitter_ns == 50ULL);
    CHECK(s.p95_jitter_ns == 95ULL);
    CHECK(s.p99_jitter_ns == 99ULL);
    CHECK(s.max_abs_jitter_ns == 100ULL);
    CHECK(s.spike_count == 50ULL);
}

void test_ring_wraparound_and_histogram() {
    qnx_rt::JitterAnalyzer<8U, 32U> a;
    CHECK(a.init({1000ULL, 1500ULL, 100ULL}));

    uint64_t t = 0ULL;
    CHECK(a.record_timestamp(t));
    // First 8 intervals have large jitter (500 ns)
    for (int i = 0; i < 8; ++i) {
        t += 1500ULL;
        CHECK(a.record_timestamp(t));
    }
    // Next 8 intervals overwrite the ring buffer with 10 ns jitter
    for (int i = 0; i < 8; ++i) {
        t += 1010ULL;
        CHECK(a.record_timestamp(t));
    }

    CHECK(a.ring_count() == 8U);
    const qnx_rt::JitterStats s = a.summarize();
    CHECK(s.interval_count == 16ULL);
    CHECK(s.max_abs_jitter_ns == 500ULL);
    CHECK(s.p50_jitter_ns == 10ULL);
    CHECK(s.p99_jitter_ns == 10ULL);

    const auto& hist = a.histogram();
    CHECK(hist[a.bucket_for_ns(500ULL)] == 8U);
    CHECK(hist[a.bucket_for_ns(10ULL)] == 8U);
}

void test_extreme_overflow_and_ub_safety() {
    {
        qnx_rt::JitterAnalyzer<16U, 32U> a;
        const uint64_t huge_period = static_cast<uint64_t>(INT64_MAX) + 5000ULL;
        CHECK(a.init({huge_period, huge_period + 1000ULL, 100ULL}));

        CHECK(a.record_timestamp(10ULL));
        // Negative excursion larger than INT64_MAX: neg_u = (INT64_MAX + 5000) - 1000 > INT64_MAX
        CHECK(a.record_timestamp(1010ULL));

        const qnx_rt::JitterStats s = a.summarize();
        CHECK(s.interval_count == 1ULL);
        CHECK(s.max_negative_jitter_ns == -INT64_MAX);
    }

    {
        qnx_rt::JitterAnalyzer<16U, 32U> b;
        CHECK(b.init({1000ULL, 2000ULL, 100ULL}));
        CHECK(b.record_timestamp(0ULL));
        // Positive excursion larger than INT64_MAX
        CHECK(b.record_timestamp(UINT64_MAX - 100ULL));
        // Another large interval to test 128-bit sum overflow protection in mean_period_ns
        CHECK(b.record_timestamp(UINT64_MAX));

        const qnx_rt::JitterStats s = b.summarize();
        CHECK(s.interval_count == 2ULL);
        CHECK(s.max_positive_jitter_ns == INT64_MAX);
        CHECK(s.mean_period_ns == (UINT64_MAX / 2ULL));
    }
}

void test_format_json_and_truncation() {
    qnx_rt::JitterAnalyzer<16U, 32U> a;
    CHECK(a.init({100000ULL, 200000ULL, 50000ULL}));
    CHECK(a.record_timestamp(1000000ULL));
    CHECK(a.record_timestamp(1120000ULL));

    char buf[1024];
    const std::size_t n = a.format_json(buf, sizeof(buf));
    CHECK(n > 50U);
    CHECK(std::strstr(buf, "\"interval_count\":1") != nullptr);
    CHECK(std::strstr(buf, "\"max_positive_jitter_ns\":20000") != nullptr);

    char tiny[16];
    const std::size_t tn = a.format_json(tiny, sizeof(tiny));
    CHECK(tn == 15U);
    CHECK(tiny[15] == '\0');
    CHECK(a.format_json(nullptr, 10U) == 0U);
    CHECK(a.format_json(tiny, 0U) == 0U);

    char tiny1[4] = {'X', 'Y', 'Z', 'W'};
    CHECK(a.format_json(tiny1, 1U) == 0U);
    CHECK(tiny1[0] == '\0');
    CHECK(tiny1[1] == 'Y');
}

void test_u64_wrap_and_max_capacity_ring() {
    {
        qnx_rt::JitterAnalyzer<16U, 32U> a;
        CHECK(a.init({100ULL, 200ULL, 50ULL}));
        CHECK(a.record_timestamp(UINT64_MAX - 10ULL));
        CHECK(a.record_timestamp(UINT64_MAX - 5ULL));
        CHECK(!a.record_timestamp(0ULL));
        CHECK(!a.record_timestamp(UINT64_MAX - 6ULL));
        CHECK(a.record_timestamp(UINT64_MAX));

        const qnx_rt::JitterStats s = a.summarize();
        CHECK(s.sample_count == 5ULL);
        CHECK(s.interval_count == 2ULL);
        CHECK(s.non_monotonic_anomalies == 2ULL);
        CHECK(s.min_period_ns == 5ULL);
        CHECK(s.max_period_ns == 5ULL);
        CHECK(s.max_negative_jitter_ns == -95LL);
    }

    {
        qnx_rt::JitterAnalyzer<4096U, 64U> ring;
        CHECK(ring.init({1000ULL, 1500ULL, 100ULL}));
        uint64_t t = 0ULL;
        CHECK(ring.record_timestamp(t));
        for (int i = 0; i < 1000; ++i) {
            t += 1800ULL;
            CHECK(ring.record_timestamp(t));
        }
        for (int i = 0; i < 4096; ++i) {
            t += 1020ULL;
            CHECK(ring.record_timestamp(t));
        }
        CHECK(ring.ring_count() == 4096U);
        const qnx_rt::JitterStats s = ring.summarize();
        CHECK(s.sample_count == 5097ULL);
        CHECK(s.interval_count == 5096ULL);
        CHECK(s.max_abs_jitter_ns == 800ULL);
        CHECK(s.p50_jitter_ns == 20ULL);
        CHECK(s.p95_jitter_ns == 20ULL);
        CHECK(s.p99_jitter_ns == 20ULL);
        CHECK(s.deadline_misses == 1000ULL);
        CHECK(s.spike_count == 1000ULL);
    }
}

}  // namespace

int main() {
    test_init_validation();
    test_basic_jitter_and_anomalies();
    test_percentiles_exact_100();
    test_ring_wraparound_and_histogram();
    test_extreme_overflow_and_ub_safety();
    test_format_json_and_truncation();
    test_u64_wrap_and_max_capacity_ring();

    if (g_failures == 0) {
        std::printf("All C++ JitterAnalyzer tests passed.\n");
        return 0;
    }
    std::fprintf(stderr, "%d C++ test check(s) failed.\n", g_failures);
    return 1;
}
