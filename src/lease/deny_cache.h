#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>

#include "metrics/metrics.h"
#include "ratelimiter/rule.h"
#include "ratelimiter/types.h"

namespace ratelimiter {

// Customers known to be out of daily quota on this instance, so their next requests are denied
// without a Redis call (src/lease/README.md, step B4). An entry lasts until the reset time Redis
// returned, so it ends at the same moment as the Redis counter. It keeps the cost Redis refused and
// covers calls of that cost or more: a smaller one may still fit what is left, so Redis decides it.
// Each entry also keeps a stamp of
// the plan it was made under: a check under a changed plan (an upgrade, step B5) ignores the entry,
// so a denial never outlives the plan that caused it, with or without a plan-change message.
//
// It also keeps a copy of a customer's burst bucket from the moment Redis denies it, with the
// arithmetic of lua/token_bucket.lua. A check the copy cannot cover is refused here. One it can cover
// takes its tokens from the copy and goes to Redis, which decides. Other instances only take tokens, so
// the copy never holds less than Redis does, up to the calls in flight: a flood over the burst costs
// Redis the calls its bucket could admit, not one per attempt.
//
// A lookup in a shard that holds no denial, the common case, is one atomic load and takes no lock.
// shortcut: a lookup in a shard with denials takes its mutex, so a flood from one over-quota
// customer contends on one shard (10 M lookups/s at 16 threads, results/2026-10-18_customer_microbench);
// make entries readable without the lock if the flood test (Week 6) shows it.
class DenyCache {
 public:
  explicit DenyCache(bool enabled = true) : enabled_(enabled) {}  // false: the Week 7 ablation only

  // Records that `customer` has no quota left for a call of `cost` for `reset_after_ms` after `now_ns`
  // (any monotonic clock, the same one passed to DeniedFor).
  void Deny(std::string_view customer, std::uint64_t plan_stamp, std::int64_t now_ns, std::uint32_t reset_after_ms,
            std::uint32_t cost = 1) {
    if (!enabled_) return;
    Shard& s = ShardOf(customer);
    std::lock_guard lock(s.mu);
    Put(s, customer, now_ns, Entry{.until_ns = now_ns + std::int64_t{reset_after_ms} * 1'000'000,
                                   .plan_stamp = plan_stamp, .cost = cost});
  }

  // Redis denied a burst: `customer`'s bucket of `limit` tokens, refilled `refill` a second, held
  // `tokens_m` thousandths. `sent_ns` is when that call was sent (at or before Redis looked, so the
  // copy is never late) and `mark` what TakeBurst gave it: calls let through since are still to be paid.
  void DenyBurst(std::string_view customer, std::uint32_t limit, double refill, std::int64_t sent_ns,
                 std::int64_t tokens_m, std::uint64_t mark) {
    if (!enabled_) return;
    Shard& s = ShardOf(customer);
    std::lock_guard lock(s.mu);
    Entry e{0, 0, true, limit, refill, sent_ns, tokens_m, mark};
    if (const auto it = s.map.find(customer); it != s.map.end()) {
      const Entry& old = it->second;
      if (!old.burst && old.cost <= 1 && old.until_ns > sent_ns) return;  // no quota for any call: that says more
      if (old.burst && old.passed > mark) {
        e.tokens_m -= static_cast<std::int64_t>(old.passed - mark) * 1000;
        e.passed = old.passed;
      }
    }
    e.until_ns = FullAt(e);
    Put(s, customer, sent_ns, e);
  }

  // The denial Redis would answer a check of `cost` now, or nullopt: only Redis can tell. The check then
  // goes to Redis, and `mark` to DenyBurst if that denies it too.
  std::optional<CheckResult> TakeBurst(std::string_view customer, std::uint32_t limit, double refill,
                                       std::uint32_t cost, std::int64_t now_ns, std::uint64_t& mark) {
    mark = 0;
    if (!enabled_) return std::nullopt;
    Shard& s = ShardOf(customer);
    if (s.size.load(std::memory_order_relaxed) == 0) return std::nullopt;
    std::lock_guard lock(s.mu);
    const auto it = s.map.find(customer);
    if (it == s.map.end() || !it->second.burst) return std::nullopt;
    Entry& e = it->second;
    if (e.until_ns <= now_ns || e.limit != limit || e.refill != refill) {  // full again, or another plan
      Erase(s, it);
      return std::nullopt;
    }
    const double need_m = cost * 1000.0;
    const double tokens_m = static_cast<double>(e.tokens_m) + static_cast<double>(now_ns - e.at_ns) / 1e6 * refill;
    if (need_m <= tokens_m) {
      e.tokens_m -= std::int64_t{cost} * 1000;
      e.until_ns = FullAt(e);
      mark = e.passed += cost;
      return std::nullopt;
    }
    hits_.Add();
    CheckResult r;
    r.reason = Reason::kRateLimited;
    r.limit = limit;
    r.remaining = tokens_m > 0 ? static_cast<std::uint32_t>(tokens_m / 1000) : 0;
    if (cost <= limit && refill > 0) {  // capped: a huge cost at a low rate is past what 32 bits hold
      r.retry_after_ms = static_cast<std::uint32_t>(std::min(4294967295.0, std::ceil((need_m - tokens_m) / refill)));
    }
    return r;
  }

  // A call TakeBurst let through did not keep its tokens (the quota or the merchant's capacity refused
  // it, or Redis did not answer): the copy may now hold less than the bucket, so it goes.
  void ForgetBurst(std::string_view customer) {
    Shard& s = ShardOf(customer);
    if (s.size.load(std::memory_order_relaxed) == 0) return;
    std::lock_guard lock(s.mu);
    if (const auto it = s.map.find(customer); it != s.map.end() && it->second.burst) Erase(s, it);
  }

  // ms until the customer's quota resets, or 0 if no denial applies to a call of `cost`: none recorded,
  // recorded for a larger call, expired, or recorded under another plan (the last two are dropped).
  std::uint32_t DeniedFor(std::string_view customer, std::uint64_t plan_stamp, std::int64_t now_ns,
                          std::uint32_t cost = 1) {
    if (!enabled_) return 0;
    Shard& s = ShardOf(customer);
    // A Deny racing this load can be missed once; that check then asks Redis, which denies too.
    if (s.size.load(std::memory_order_relaxed) == 0) return 0;
    std::lock_guard lock(s.mu);
    const auto it = s.map.find(customer);
    if (it == s.map.end() || it->second.burst) return 0;
    if (it->second.until_ns <= now_ns || it->second.plan_stamp != plan_stamp) {
      Erase(s, it);
      return 0;
    }
    if (cost < it->second.cost) return 0;
    hits_.Add();
    return static_cast<std::uint32_t>((it->second.until_ns - now_ns + 999'999) / 1'000'000);
  }

  void Clear(std::string_view customer) {  // a plan-change message (Week 4 plan cache)
    Shard& s = ShardOf(customer);
    std::lock_guard lock(s.mu);
    if (const auto it = s.map.find(customer); it != s.map.end()) Erase(s, it);
  }

  std::uint64_t Hits() const { return hits_.Value(); }  // checks denied without a Redis call

  std::size_t Size() {
    std::size_t n = 0;
    for (Shard& s : shards_) {
      std::lock_guard lock(s.mu);
      n += s.map.size();
    }
    return n;
  }

 private:
  struct Entry {  // a customer's last denial, of either kind
    std::int64_t until_ns;
    std::uint64_t plan_stamp;  // a quota denial's
    bool burst{false};         // a burst denial's: the copy of the bucket, `tokens_m` at `at_ns`
    std::uint32_t limit{0};
    double refill{0};
    std::int64_t at_ns{0}, tokens_m{0};
    std::uint64_t passed{0};  // units let through to Redis since the copy was made
    std::uint32_t cost{0};     // a quota denial's: the cost Redis refused
  };
  // When the copy is full and says nothing any more; a day at most (Redis forgets one that never refills then).
  static std::int64_t FullAt(const Entry& e) {
    constexpr double kDayMs = 86'400'000;
    const double missing_m = e.limit * 1000.0 - static_cast<double>(e.tokens_m);
    return e.at_ns + static_cast<std::int64_t>((e.refill > 0 ? std::min(kDayMs, missing_m / e.refill) : kDayMs) * 1e6);
  }
  struct alignas(64) Shard {  // a lookup reads `size` of its shard only: no false sharing with others
    std::mutex mu;
    std::unordered_map<std::string, Entry, StringHash, std::equal_to<>> map;
    std::size_t sweep_at = kMinSweep;
    std::atomic<std::size_t> size{0};  // map.size(), written under mu, read without it
  };
  static constexpr std::size_t kShards = 64;
  static constexpr std::size_t kMinSweep = 1024;

  Shard& ShardOf(std::string_view customer) { return shards_[StringHash{}(customer) % kShards]; }

  static void Put(Shard& s, std::string_view customer, std::int64_t now_ns, const Entry& e) {  // under s.mu
    if (const auto it = s.map.find(customer); it != s.map.end()) {  // a flood updates it: no new key string
      it->second = e;
      return;
    }
    s.map.emplace(std::string(customer), e);
    if (s.map.size() >= s.sweep_at) Sweep(s, now_ns);
    s.size.store(s.map.size(), std::memory_order_relaxed);
  }
  template <typename It>
  static void Erase(Shard& s, It it) {  // under s.mu
    s.map.erase(it);
    s.size.store(s.map.size(), std::memory_order_relaxed);
  }

  // Drops expired entries of customers who never came back. The threshold doubles with what is left,
  // so a shard full of live denials is swept O(1) times per insert on average.
  static void Sweep(Shard& s, std::int64_t now_ns) {
    std::erase_if(s.map, [now_ns](const auto& kv) { return kv.second.until_ns <= now_ns; });
    s.sweep_at = std::max(kMinSweep, 2 * s.map.size());
  }

  const bool enabled_;
  std::array<Shard, kShards> shards_;
  Counter hits_;
};

}  // namespace ratelimiter
