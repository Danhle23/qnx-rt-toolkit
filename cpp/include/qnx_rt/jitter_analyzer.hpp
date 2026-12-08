#ifndef QNX_RT_JITTER_ANALYZER_HPP
#define QNX_RT_JITTER_ANALYZER_HPP

#include <array>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cinttypes>
#include <time.h>

#ifdef __QNXNTO__
#include <sys/neutrino.h>
#include <sys/syspage.h>
#endif

namespace qnx_rt {

struct JitterConfig {
    uint64_t expected_period_ns = 0ULL;
    uint64_t deadline_ns = 0ULL;
    uint64_t spike_threshold_ns = 0ULL;
};

struct JitterStats {
    uint64_t sample_count = 0ULL;
    uint64_t interval_count = 0ULL;
    uint64_t min_period_ns = 0ULL;
    uint64_t max_period_ns = 0ULL;
    uint64_t mean_period_ns = 0ULL;
    int64_t max_positive_jitter_ns = 0LL;
    int64_t max_negative_jitter_ns = 0LL;
    uint64_t max_abs_jitter_ns = 0ULL;
    uint64_t p50_jitter_ns = 0ULL;
    uint64_t p95_jitter_ns = 0ULL;
    uint64_t p99_jitter_ns = 0ULL;
    uint64_t deadline_misses = 0ULL;
    uint64_t spike_count = 0ULL;
    uint64_t non_monotonic_anomalies = 0ULL;
};

inline uint64_t monotonic_now_ns() noexcept {
#ifdef __QNXNTO__
    const uint64_t cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    if (cps > 0ULL) {
        const uint64_t cycles = ClockCycles();
        const uint64_t sec = cycles / cps;
        const uint64_t rem = cycles % cps;
#ifdef __SIZEOF_INT128__
        const unsigned __int128 scaled =
            (static_cast<unsigned __int128>(rem) * 1000000000ULL) / cps;
        return sec * 1000000000ULL + static_cast<uint64_t>(scaled);
#else
        if (rem <= (UINT64_MAX / 1000000000ULL)) {
            return sec * 1000000000ULL + (rem * 1000000000ULL) / cps;
        }
#endif
    }
#endif
    struct timespec ts {};
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0ULL;
    }
    if (ts.tv_sec < 0 || ts.tv_nsec < 0) {
        return 0ULL;
    }
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(ts.tv_nsec);
}

namespace detail {

inline uint64_t div_u128_by_u64(uint64_t hi, uint64_t lo, uint64_t divisor) noexcept {
    if (divisor == 0ULL) {
        return 0ULL;
    }
    if (hi == 0ULL) {
        return lo / divisor;
    }
#ifdef __SIZEOF_INT128__
    const unsigned __int128 combined =
        (static_cast<unsigned __int128>(hi) << 64U) | static_cast<unsigned __int128>(lo);
    const unsigned __int128 q = combined / divisor;
    if (q > static_cast<unsigned __int128>(UINT64_MAX)) {
        return UINT64_MAX;
    }
    return static_cast<uint64_t>(q);
#else
    uint64_t rem = hi % divisor;
    uint64_t q = 0ULL;
    for (int bit = 63; bit >= 0; --bit) {
        const uint64_t next_bit = (lo >> static_cast<unsigned>(bit)) & 1ULL;
        const bool carry = (rem >> 63U) != 0ULL;
        rem = (rem << 1U) | next_bit;
        if (carry || rem >= divisor) {
            rem -= divisor;
            q |= (1ULL << static_cast<unsigned>(bit));
        }
    }
    return q;
#endif
}

template <std::size_t Capacity>
inline void sift_down(std::array<uint64_t, Capacity>& arr,
                      std::size_t root,
                      std::size_t count) noexcept {
    std::size_t current = root;
    while (true) {
        const std::size_t left = current * 2U + 1U;
        if (left >= count) {
            break;
        }
        std::size_t largest = current;
        if (arr[left] > arr[largest]) {
            largest = left;
        }
        const std::size_t right = left + 1U;
        if (right < count && arr[right] > arr[largest]) {
            largest = right;
        }
        if (largest == current) {
            break;
        }
        const uint64_t tmp = arr[current];
        arr[current] = arr[largest];
        arr[largest] = tmp;
        current = largest;
    }
}

template <std::size_t Capacity>
inline void heapsort_prefix(std::array<uint64_t, Capacity>& arr, std::size_t count) noexcept {
    if (count < 2U) {
        return;
    }
    std::size_t idx = count / 2U;
    while (idx > 0U) {
        --idx;
        sift_down(arr, idx, count);
    }
    std::size_t end = count;
    while (end > 1U) {
        --end;
        const uint64_t tmp = arr[0];
        arr[0] = arr[end];
        arr[end] = tmp;
        sift_down(arr, 0U, end);
    }
}

inline uint64_t nearest_rank(const uint64_t* sorted,
                             std::size_t count,
                             uint64_t percentile) noexcept {
    if (count == 0U) {
        return 0ULL;
    }
    const uint64_t n = static_cast<uint64_t>(count);
    uint64_t rank = (percentile * n + 99ULL) / 100ULL;
    if (rank == 0ULL) {
        rank = 1ULL;
    }
    if (rank > n) {
        rank = n;
    }
    return sorted[static_cast<std::size_t>(rank - 1ULL)];
}

}  // namespace detail

template <std::size_t Capacity = 1024U, std::size_t NumBuckets = 32U>
class JitterAnalyzer {
    static_assert(Capacity >= 2U && Capacity <= 4096U,
                  "Capacity must be in [2, 4096] so summarize() fits safely on QNX RT stacks");
    static_assert(NumBuckets >= 1U && NumBuckets <= 64U,
                  "NumBuckets must be in [1, 64]");

public:
    JitterAnalyzer() noexcept = default;

    bool init(const JitterConfig& cfg) noexcept {
        if (cfg.expected_period_ns == 0ULL || cfg.deadline_ns == 0ULL) {
            initialized_ = false;
            return false;
        }
        cfg_ = cfg;
        reset();
        initialized_ = true;
        return true;
    }

    void reset() noexcept {
        has_prev_ = false;
        prev_timestamp_ns_ = 0ULL;
        sample_count_ = 0ULL;
        interval_count_ = 0ULL;
        min_period_ns_ = UINT64_MAX;
        max_period_ns_ = 0ULL;
        period_sum_lo_ = 0ULL;
        period_sum_hi_ = 0ULL;
        max_positive_jitter_ns_ = 0LL;
        max_negative_jitter_ns_ = 0LL;
        max_abs_jitter_ns_ = 0ULL;
        deadline_misses_ = 0ULL;
        spike_count_ = 0ULL;
        non_monotonic_anomalies_ = 0ULL;
        jitter_ring_.fill(0ULL);
        histogram_.fill(0U);
    }

    bool record_timestamp(uint64_t timestamp_ns) noexcept {
        if (!initialized_) {
            return false;
        }
        ++sample_count_;
        if (!has_prev_) {
            has_prev_ = true;
            prev_timestamp_ns_ = timestamp_ns;
            return true;
        }
        if (timestamp_ns < prev_timestamp_ns_) {
            ++non_monotonic_anomalies_;
            return false;
        }

        const uint64_t delta_ns = timestamp_ns - prev_timestamp_ns_;
        prev_timestamp_ns_ = timestamp_ns;

        if (delta_ns < min_period_ns_) {
            min_period_ns_ = delta_ns;
        }
        if (delta_ns > max_period_ns_) {
            max_period_ns_ = delta_ns;
        }

        const uint64_t old_lo = period_sum_lo_;
        period_sum_lo_ += delta_ns;
        if (period_sum_lo_ < old_lo) {
            ++period_sum_hi_;
        }

        uint64_t abs_jitter = 0ULL;
        if (delta_ns >= cfg_.expected_period_ns) {
            const uint64_t pos_u = delta_ns - cfg_.expected_period_ns;
            abs_jitter = pos_u;
            const uint64_t clamped =
                (pos_u > static_cast<uint64_t>(INT64_MAX))
                    ? static_cast<uint64_t>(INT64_MAX)
                    : pos_u;
            const int64_t signed_pos = static_cast<int64_t>(clamped);
            if (signed_pos > max_positive_jitter_ns_) {
                max_positive_jitter_ns_ = signed_pos;
            }
        } else {
            const uint64_t neg_u = cfg_.expected_period_ns - delta_ns;
            abs_jitter = neg_u;
            const uint64_t clamped =
                (neg_u > static_cast<uint64_t>(INT64_MAX))
                    ? static_cast<uint64_t>(INT64_MAX)
                    : neg_u;
            const int64_t signed_neg = -static_cast<int64_t>(clamped);
            if (signed_neg < max_negative_jitter_ns_) {
                max_negative_jitter_ns_ = signed_neg;
            }
        }

        if (abs_jitter > max_abs_jitter_ns_) {
            max_abs_jitter_ns_ = abs_jitter;
        }
        if (delta_ns > cfg_.deadline_ns) {
            ++deadline_misses_;
        }
        if (abs_jitter > cfg_.spike_threshold_ns) {
            ++spike_count_;
        }

        const std::size_t slot = static_cast<std::size_t>(interval_count_ % Capacity);
        jitter_ring_[slot] = abs_jitter;
        ++interval_count_;

        const std::size_t bucket = bucket_for_ns(abs_jitter);
        if (histogram_[bucket] < UINT32_MAX) {
            ++histogram_[bucket];
        }
        return true;
    }

    JitterStats summarize() const noexcept {
        JitterStats stats{};
        stats.sample_count = sample_count_;
        stats.interval_count = interval_count_;
        stats.non_monotonic_anomalies = non_monotonic_anomalies_;
        if (interval_count_ == 0ULL) {
            return stats;
        }

        stats.min_period_ns = min_period_ns_;
        stats.max_period_ns = max_period_ns_;
        stats.mean_period_ns =
            detail::div_u128_by_u64(period_sum_hi_, period_sum_lo_, interval_count_);
        stats.max_positive_jitter_ns = max_positive_jitter_ns_;
        stats.max_negative_jitter_ns = max_negative_jitter_ns_;
        stats.max_abs_jitter_ns = max_abs_jitter_ns_;
        stats.deadline_misses = deadline_misses_;
        stats.spike_count = spike_count_;

        const std::size_t active_count =
            (interval_count_ < Capacity)
                ? static_cast<std::size_t>(interval_count_)
                : Capacity;
        std::array<uint64_t, Capacity> scratch{};
        for (std::size_t i = 0U; i < active_count; ++i) {
            scratch[i] = jitter_ring_[i];
        }
        detail::heapsort_prefix(scratch, active_count);

        stats.p50_jitter_ns = detail::nearest_rank(scratch.data(), active_count, 50ULL);
        stats.p95_jitter_ns = detail::nearest_rank(scratch.data(), active_count, 95ULL);
        stats.p99_jitter_ns = detail::nearest_rank(scratch.data(), active_count, 99ULL);
        return stats;
    }

    std::size_t format_json(char* out, std::size_t out_cap) const noexcept {
        if (out == nullptr || out_cap == 0U) {
            return 0U;
        }
        const JitterStats s = summarize();
        const int written = std::snprintf(
            out,
            out_cap,
            "{\"sample_count\":%" PRIu64
            ",\"interval_count\":%" PRIu64
            ",\"expected_period_ns\":%" PRIu64
            ",\"deadline_ns\":%" PRIu64
            ",\"spike_threshold_ns\":%" PRIu64
            ",\"min_period_ns\":%" PRIu64
            ",\"max_period_ns\":%" PRIu64
            ",\"mean_period_ns\":%" PRIu64
            ",\"max_positive_jitter_ns\":%" PRId64
            ",\"max_negative_jitter_ns\":%" PRId64
            ",\"max_abs_jitter_ns\":%" PRIu64
            ",\"p50_jitter_ns\":%" PRIu64
            ",\"p95_jitter_ns\":%" PRIu64
            ",\"p99_jitter_ns\":%" PRIu64
            ",\"deadline_misses\":%" PRIu64
            ",\"spike_count\":%" PRIu64
            ",\"non_monotonic_anomalies\":%" PRIu64 "}",
            s.sample_count,
            s.interval_count,
            cfg_.expected_period_ns,
            cfg_.deadline_ns,
            cfg_.spike_threshold_ns,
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
        if (written < 0) {
            out[0] = '\0';
            return 0U;
        }
        const std::size_t needed = static_cast<std::size_t>(written);
        return (needed >= out_cap) ? (out_cap - 1U) : needed;
    }

    static constexpr std::size_t bucket_for_ns(uint64_t ns) noexcept {
        if (ns == 0ULL) {
            return 0U;
        }
        std::size_t b = 1U;
        uint64_t val = ns;
        while (val > 1ULL && b + 1U < NumBuckets) {
            val >>= 1U;
            ++b;
        }
        return b;
    }

    bool initialized() const noexcept { return initialized_; }
    const JitterConfig& config() const noexcept { return cfg_; }
    const std::array<uint32_t, NumBuckets>& histogram() const noexcept { return histogram_; }
    std::size_t ring_count() const noexcept {
        return (interval_count_ < Capacity)
                   ? static_cast<std::size_t>(interval_count_)
                   : Capacity;
    }

private:
    JitterConfig cfg_{};
    bool initialized_ = false;
    bool has_prev_ = false;
    uint64_t prev_timestamp_ns_ = 0ULL;
    uint64_t sample_count_ = 0ULL;
    uint64_t interval_count_ = 0ULL;
    uint64_t min_period_ns_ = UINT64_MAX;
    uint64_t max_period_ns_ = 0ULL;
    uint64_t period_sum_lo_ = 0ULL;
    uint64_t period_sum_hi_ = 0ULL;
    int64_t max_positive_jitter_ns_ = 0LL;
    int64_t max_negative_jitter_ns_ = 0LL;
    uint64_t max_abs_jitter_ns_ = 0ULL;
    uint64_t deadline_misses_ = 0ULL;
    uint64_t spike_count_ = 0ULL;
    uint64_t non_monotonic_anomalies_ = 0ULL;
    std::array<uint64_t, Capacity> jitter_ring_{};
    std::array<uint32_t, NumBuckets> histogram_{};
};

}  // namespace qnx_rt

#endif  // QNX_RT_JITTER_ANALYZER_HPP
