#include "lease/deny_cache.h"

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <limits>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace ratelimiter {
namespace {

constexpr std::int64_t kMs = 1'000'000;

TEST(DenyCache, DeniesUntilTheResetRedisReturned) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 0), 60'000u);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 59'999 * kMs), 1u);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 60'000 * kMs), 0u);  // reset reached: entry gone
  EXPECT_EQ(c.Size(), 0u);
  EXPECT_EQ(c.DeniedFor("cust:2", 7, 0), 0u);  // never denied
}

TEST(DenyCache, ADisabledCacheNeverDenies) {  // the Week 7 ablation switch
  DenyCache c(false);
  c.Deny("cust:1", 7, 0, 60'000);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 1), 0u);
  EXPECT_EQ(c.Size(), 0u);
}

TEST(DenyCache, AnotherPlanIgnoresAndDropsTheDenial) {  // step B5: an upgrade applies at once
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  EXPECT_EQ(c.DeniedFor("cust:1", 8, kMs), 0u);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs), 0u);  // dropped, not kept for the old plan
}

TEST(DenyCache, ClearOnAPlanChangeMessage) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  c.Deny("cust:2", 7, 0, 60'000);
  c.Clear("cust:1");
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 0), 0u);
  EXPECT_EQ(c.DeniedFor("cust:2", 7, 0), 60'000u);
}

TEST(DenyCache, ALaterDenialReplacesTheEarlierOne) {  // e.g. a cap customer's overage ran out later
  DenyCache c;
  c.Deny("cust:1", 7, 0, 1'000);
  c.Deny("cust:1", 8, 0, 60'000);
  EXPECT_EQ(c.DeniedFor("cust:1", 8, 2'000 * kMs), 58'000u);
  EXPECT_EQ(c.Size(), 1u);
}

// ---- a customer's burst: the copy of the bucket Redis last denied ----

struct Burst {  // a bucket of 10 tokens, 100 a second: one every 10 ms
  std::optional<CheckResult> Take(std::uint32_t cost, std::int64_t at_ms) { return c.TakeBurst("cust:1", 10, 100, cost, at_ms * kMs, mark); }
  DenyCache c;
  std::uint64_t mark = 0;
};

TEST(DenyCacheBurst, AnswersAsRedisWouldUntilTheTokensAreThere) {
  Burst b;
  EXPECT_FALSE(b.Take(1, 0));  // nothing known: Redis decides
  b.c.DenyBurst("cust:1", 10, 100, 0, 500, b.mark);  // half a token
  auto r = b.Take(1, 2);
  ASSERT_TRUE(r);
  EXPECT_FALSE(r->allowed);
  EXPECT_EQ(r->reason, Reason::kRateLimited);
  EXPECT_EQ(r->limit, 10u);
  EXPECT_EQ(r->retry_after_ms, 3u);  // 0.7 of a token now, 100 a second
  EXPECT_EQ(b.Take(4, 20)->remaining, 2u);  // 2.5 tokens, too few for 4
  EXPECT_EQ(b.Take(11, 20)->retry_after_ms, 0u);  // more than the bucket ever holds: waiting does not help
  EXPECT_FALSE(b.Take(1, 20));
}

// What it lets through it counts, so while Redis is still answering no more calls follow than the bucket
// could admit: without that, a large plan's flood goes to Redis whole for as long as each reply takes.
TEST(DenyCacheBurst, LetsThroughOnlyWhatTheBucketCouldAdmit) {
  Burst b;
  b.c.DenyBurst("cust:1", 10, 100, 0, 0, b.mark);
  int passed = 0;
  for (int ms = 1; ms <= 1000; ++ms) {
    for (int i = 0; i < 20; ++i) passed += !b.Take(1, ms);
  }
  EXPECT_EQ(passed, 100);  // a second's refill, of 20,000 calls
}

TEST(DenyCacheBurst, ADenialStillOwesTheCallsSentAfterIt) {
  Burst b;
  b.c.DenyBurst("cust:1", 10, 100, 0, 0, b.mark);
  ASSERT_FALSE(b.Take(1, 50));  // five tokens there; this call takes one
  const std::uint64_t first = b.mark;
  ASSERT_FALSE(b.Take(2, 50));  // still in flight when the answer to the first comes
  b.c.DenyBurst("cust:1", 10, 100, 50 * kMs, 900, first);  // another instance had used the bucket
  EXPECT_EQ(b.Take(1, 60)->retry_after_ms, 11u);  // 0.9 - 2 + 1 = -0.1 of a token
  EXPECT_FALSE(b.Take(1, 71));
}

TEST(DenyCacheBurst, EndsWithAFullBucketAnotherPlanOrACallThatKeptItsTokens) {
  Burst b;
  const auto deny = [&b] { b.c.DenyBurst("cust:1", 10, 100, 0, 0, 0); };
  deny();
  EXPECT_FALSE(b.Take(11, 100));  // full: the copy says nothing any more, even of a call that cannot pass
  EXPECT_EQ(b.c.Size(), 0u);
  deny();
  EXPECT_FALSE(b.c.TakeBurst("cust:1", 20, 100, 1, 1 * kMs, b.mark));  // an upgrade applies at once
  EXPECT_EQ(b.c.Size(), 0u);
  deny();
  b.c.ForgetBurst("cust:1");
  EXPECT_FALSE(b.Take(1, 1));
}

TEST(DenyCache, ARefusedLargeCallDoesNotRefuseASmallerOne) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000, 10);  // 5 units left: a call of 10 did not fit
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs, 10), 59'999u);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs, 11), 59'999u);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs, 9), 0u);   // may fit: Redis decides
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs, 10), 59'999u);  // and the large call stays refused
  c.Deny("cust:1", 7, kMs, 59'999, 1);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs, 1), 59'999u);
}

TEST(DenyCacheBurst, ASmallCallOverItsBurstIsRememberedAfterALargeOneRanOutOfQuota) {
  Burst b;
  b.c.Deny("cust:1", 7, 0, 60'000, 10);
  b.c.DenyBurst("cust:1", 10, 100, 0, 0, 0);
  EXPECT_TRUE(b.Take(1, 1));  // else a flood of small calls would reach Redis every time
}

TEST(DenyCacheBurst, TheTwoKindsOfDenialDoNotMix) {
  Burst b;
  b.c.DenyBurst("cust:1", 10, 100, 0, 0, 0);
  EXPECT_EQ(b.c.DeniedFor("cust:1", 7, 1 * kMs), 0u);  // over its burst is not out of quota
  EXPECT_TRUE(b.Take(1, 1));
  b.c.Deny("cust:1", 7, 1 * kMs, 60'000);
  EXPECT_FALSE(b.Take(1, 2));  // out of quota says more, and DeniedFor is asked first
  b.c.DenyBurst("cust:1", 10, 100, 0, 0, 0);  // an answer that was still in flight
  b.c.ForgetBurst("cust:1");
  EXPECT_EQ(b.c.DeniedFor("cust:1", 7, 1 * kMs), 60'000u);
}

TEST(DenyCacheBurst, ABucketThatNeverRefillsIsAskedAgainAfterADay) {
  Burst b;
  b.c.DenyBurst("cust:1", 10, 0, 0, 0, 0);
  const auto take = [&b](std::int64_t at_ms) { return b.c.TakeBurst("cust:1", 10, 0, 1, at_ms * kMs, b.mark); };
  EXPECT_EQ(take(86'399'999)->retry_after_ms, 0u);
  EXPECT_FALSE(take(86'400'000));  // Redis has forgotten the bucket by then: full
}

TEST(DenyCacheBurst, ARetryTimePast32BitsIsCapped) {
  Burst b;
  b.c.DenyBurst("cust:1", 4'000'000'000, 1, 0, 0, 0);
  EXPECT_EQ(b.c.TakeBurst("cust:1", 4'000'000'000, 1, 4'000'000'000, 0, b.mark)->retry_after_ms, 4'294'967'295u);
}

TEST(DenyCacheBurst, ManyThreadsTogetherLetThroughNoMoreThanTheBucketHolds) {  // for TSan as well
  DenyCache c;
  c.DenyBurst("cust:1", 1000, 1, 0, 0, 0);
  std::atomic<int> passed{0};
  std::vector<std::thread> threads;
  for (int t = 0; t < 8; ++t) {
    threads.emplace_back([&] {
      std::uint64_t mark;
      for (int i = 0; i < 5'000; ++i) passed += !c.TakeBurst("cust:1", 1000, 1, 1, 500'000 * kMs, mark);
    });
  }
  for (auto& th : threads) th.join();
  EXPECT_EQ(passed, 500);
}

TEST(DenyCache, ConcurrentDenyCheckAndClearAreSafe) {  // for TSan: shards are shared by threads
  DenyCache c;
  std::vector<std::thread> threads;
  for (int t = 0; t < 8; ++t) {
    threads.emplace_back([&c, t] {
      for (int i = 0; i < 5'000; ++i) {
        const std::string customer = "cust:" + std::to_string(i % 64);
        if ((i + t) % 3 == 0) c.Deny(customer, 1, i, 60'000);
        if ((i + t) % 3 == 1) c.DeniedFor(customer, 1, i);
        if ((i + t) % 7 == 0) c.Clear(customer);
      }
    });
  }
  for (auto& th : threads) th.join();
  EXPECT_LE(c.Size(), 64u);
}

TEST(DenyCache, CustomersWhoNeverComeBackAreSweptAway) {
  DenyCache c;
  for (int i = 0; i < 200'000; ++i) c.Deny("cust:" + std::to_string(i), 1, i * kMs, 1);  // each expires 1 ms later
  EXPECT_LT(c.Size(), 200'000u / 2);  // expired entries were dropped as the shards grew
  EXPECT_EQ(c.DeniedFor("cust:199999", 1, 199'999 * kMs), 1u);  // the live one is kept
}


// ---- Week 4 edge cases (2026-11-01) ----

TEST(DenyCache, ADenialThatEndsNowDeniesNothing) {
  DenyCache c;
  c.Deny("cust:1", 7, 5 * kMs, 0);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 5 * kMs), 0u);
  EXPECT_EQ(c.Size(), 0u);
}

TEST(DenyCache, TheTimeLeftRoundsUpSoItIsNeverZeroWhileDenied) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 1), 60'000u);              // 1 ns in
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 60'000 * kMs - 1), 1u);    // 1 ns before the reset
}

TEST(DenyCache, TheLongestResetDoesNotOverflow) {
  DenyCache c;
  const std::uint32_t longest = std::numeric_limits<std::uint32_t>::max();  // about 49.7 days
  c.Deny("cust:1", 7, 0, longest);
  EXPECT_EQ(c.DeniedFor("cust:1", 7, 0), longest);
}

TEST(DenyCache, ClearingACustomerItNeverDeniedIsHarmless) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  c.Clear("nobody");
  EXPECT_EQ(c.DeniedFor("cust:1", 7, kMs), 59'999u);
}

TEST(DenyCache, CustomersDifferingByOneByteAreKeptApart) {
  DenyCache c;
  c.Deny("cust:1", 7, 0, 60'000);
  for (const char* other : {"cust:10", "cust:", "Cust:1", "cust:1 "}) EXPECT_EQ(c.DeniedFor(other, 7, kMs), 0u) << other;
  EXPECT_GT(c.DeniedFor("cust:1", 7, kMs), 0u);
}

TEST(DenyCache, TenThousandDenialsAreAllKeptUntilTheirReset) {
  DenyCache c;
  for (int i = 0; i < 10'000; ++i) c.Deny("cust:" + std::to_string(i), 7, 0, 60'000);
  EXPECT_EQ(c.Size(), 10'000u);
  int denied = 0;
  for (int i = 0; i < 10'000; ++i) denied += c.DeniedFor("cust:" + std::to_string(i), 7, kMs) > 0;
  EXPECT_EQ(denied, 10'000);
}

}  // namespace
}  // namespace ratelimiter
