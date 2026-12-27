// RedisPPBackend against the dev Redis Cluster (docker/docker-compose.dev.yml). Seed node: env
// RL_TEST_CLUSTER="host:port" (default 127.0.0.1:7001). Skipped, not failed, when unreachable.
#include <gtest/gtest.h>
#include <sw/redis++/redis++.h>

#include <atomic>
#include <chrono>
#include <future>
#include <memory>
#include <string>
#include <thread>
#include <utility>

#include "it_cluster.h"
#include "redis/keys.h"
#include "redis/redispp_backend.h"

namespace ratelimiter {
namespace {

class RedisBackendIT : public ::testing::Test {
 protected:
  void SetUp() override {
    admin_ = ConnectAdmin();
    if (!admin_) GTEST_SKIP() << "Redis Cluster not reachable at " << ClusterSeed().first << ":" << ClusterSeed().second;
    backend_ = std::make_unique<RedisPPBackend>(ClusterSeed().first, ClusterSeed().second,
                                                std::string(RL_SOURCE_DIR) + "/lua");
  }

  static ScriptResult EvalSync(RedisBackend& b, const Rule& rule, std::string_view key) {
    std::promise<ScriptResult> p;
    b.Eval(rule, key, 1, [&p](const ScriptResult& r) { p.set_value(r); });
    return p.get_future().get();
  }

  void FlushScriptsOnEveryMaster() {
    admin_->for_each([](sw::redis::Redis& master) { master.command("SCRIPT", "FLUSH"); });
  }

  std::unique_ptr<sw::redis::RedisCluster> admin_;
  std::unique_ptr<RedisPPBackend> backend_;
};

// The same budget (5) under each algorithm. Windows are an hour long so no window boundary falls
// inside the test.
const Rule kAllAlgorithms[] = {
    {.name = "it_tb", .limit = 5, .refill_per_sec = 1},
    {.name = "it_sw", .algorithm = Algorithm::kSlidingWindow, .limit = 5, .window_ms = 3'600'000},
    {.name = "it_fw", .algorithm = Algorithm::kFixedWindow, .limit = 5, .window_ms = 3'600'000},
    {.name = "it_q", .algorithm = Algorithm::kQuota, .limit = 5},
};

TEST_F(RedisBackendIT, EveryAlgorithmAdmitsExactlyTheLimitThenDenies) {
  for (const Rule& rule : kAllAlgorithms) {
    SCOPED_TRACE(rule.name);
    admin_->del(RedisKey(rule, "it:b1"));
    for (int i = 4; i >= 0; --i) {
      const auto r = EvalSync(*backend_, rule, "it:b1");
      ASSERT_FALSE(r.redis_error);
      EXPECT_TRUE(r.allowed);
      EXPECT_EQ(r.remaining, static_cast<std::uint32_t>(i));
    }
    const auto d = EvalSync(*backend_, rule, "it:b1");
    ASSERT_FALSE(d.redis_error);
    EXPECT_FALSE(d.allowed);
    EXPECT_GT(d.retry_after_ms, 0u);
  }
}

TEST_F(RedisBackendIT, QuotaDenialRetriesAtTheDailyReset) {
  const Rule& quota = kAllAlgorithms[3];
  admin_->del(RedisKey(quota, "it:b2"));
  const auto first = EvalSync(*backend_, quota, "it:b2");
  EXPECT_GT(first.reset_after_ms, 0u);
  EXPECT_LE(first.reset_after_ms, 86'400'000u);
  EXPECT_EQ(first.retry_after_ms, 0u);
  for (int i = 0; i < 4; ++i) EvalSync(*backend_, quota, "it:b2");
  const auto d = EvalSync(*backend_, quota, "it:b2");
  EXPECT_FALSE(d.allowed);
  EXPECT_EQ(d.retry_after_ms, d.reset_after_ms);
}

// Calls fired without waiting share each connection's pipeline; every reply must reach its own
// caller. Two keys with different limits, interleaved: a reply delivered to the wrong caller shows
// up as a wrong admitted count.
TEST_F(RedisBackendIT, PipelinedRepliesReachTheirOwnCallers) {
  const Rule a{.name = "it_pipe_a", .limit = 300, .refill_per_sec = 0.001};
  const Rule b{.name = "it_pipe_b", .limit = 700, .refill_per_sec = 0.001};
  admin_->del(RedisKey(a, "it:hp"));
  admin_->del(RedisKey(b, "it:hp"));

  std::atomic<int> allowed_a{0}, allowed_b{0}, errors{0}, pending{2000};
  std::promise<void> all_done;
  auto count = [&](std::atomic<int>& allowed) {
    return [&](const ScriptResult& r) {
      if (r.redis_error) ++errors;
      if (r.allowed) ++allowed;
      if (--pending == 0) all_done.set_value();
    };
  };
  for (int i = 0; i < 1000; ++i) {
    backend_->Eval(a, "it:hp", 1, count(allowed_a));
    backend_->Eval(b, "it:hp", 1, count(allowed_b));
  }
  all_done.get_future().get();
  EXPECT_EQ(errors.load(), 0);
  EXPECT_EQ(allowed_a.load(), 300);
  EXPECT_EQ(allowed_b.load(), 700);
}

// 1,000 quota calls for 100 customers spread over all masters, with every script cache flushed in
// the middle: NOSCRIPT must fall back to EVAL, and each call must count exactly once.
TEST_F(RedisBackendIT, QuotaCountsExactlyAcrossTheClusterWhileScriptsAreFlushed) {
  const Rule quota{.name = "it_count", .algorithm = Algorithm::kQuota, .limit = 1000};
  const auto customer = [](int i) { return "it:c" + std::to_string(i); };
  for (int i = 0; i < 100; ++i) admin_->del(RedisKey(quota, customer(i)));

  std::atomic<int> errors{0}, pending{1000};
  std::promise<void> all_done;
  const auto fire_round = [&] {  // one call per customer
    for (int i = 0; i < 100; ++i) {
      backend_->Eval(quota, customer(i), 1, [&](const ScriptResult& r) {
        if (r.redis_error || !r.allowed) ++errors;
        if (--pending == 0) all_done.set_value();
      });
    }
  };
  for (int round = 0; round < 5; ++round) fire_round();
  FlushScriptsOnEveryMaster();
  for (int round = 0; round < 5; ++round) fire_round();
  all_done.get_future().get();

  EXPECT_EQ(errors.load(), 0);
  for (int i = 0; i < 100; ++i) {
    EXPECT_EQ(admin_->hget(RedisKey(quota, customer(i)), "used").value_or("missing"), "10") << customer(i);
  }
}

// The quota key and the request key share the customer's hash tag, so one script on one master
// reads and writes both. A retry with the same id is answered from the stored result. Customers on
// several masters, with the script cache flushed so the first call of each goes through EVAL.
TEST_F(RedisBackendIT, RequestIdCountsARetryOnceOnEveryMaster) {
  FlushScriptsOnEveryMaster();
  const Rule quota{.name = "it_req", .algorithm = Algorithm::kQuota, .limit = 10};
  for (int c = 0; c < 6; ++c) {
    const std::string customer = "it:req" + std::to_string(c);
    SCOPED_TRACE(customer);
    admin_->del(RedisKey(quota, customer));
    for (const char* id : {"abc", "def"}) admin_->del(RequestKey(quota, customer, id));  // answers live 5 min
    const auto eval = [&](std::string_view id) {
      std::promise<ScriptResult> p;
      backend_->Eval(quota, customer, 1, id, [&p](const ScriptResult& r) { p.set_value(r); });
      return p.get_future().get();
    };
    const auto first = eval("abc");
    const auto retry = eval("abc");
    ASSERT_FALSE(first.redis_error);
    ASSERT_FALSE(retry.redis_error);
    EXPECT_TRUE(retry.allowed);
    EXPECT_EQ(retry.remaining, first.remaining);
    EXPECT_FALSE(first.replayed);
    EXPECT_TRUE(retry.replayed);  // so usage events skip it
    EXPECT_EQ(admin_->hget(RedisKey(quota, customer), "used").value_or(""), "1");
    EXPECT_EQ(eval("def").remaining, 8u);  // another id is another request
  }
}

TEST_F(RedisBackendIT, ReturnGivesTokensBackUpToTheCapacity) {
  const Rule rule{.name = "it_ret", .limit = 5, .refill_per_sec = 0.001};
  admin_->del(RedisKey(rule, "it:ret"));
  for (int i = 0; i < 5; ++i) EvalSync(*backend_, rule, "it:ret");
  EXPECT_FALSE(EvalSync(*backend_, rule, "it:ret").allowed);
  std::promise<ScriptResult> p;
  backend_->Return(rule, "it:ret", 1, [&p](const ScriptResult& r) { p.set_value(r); });
  const auto r = p.get_future().get();
  ASSERT_FALSE(r.redis_error);
  EXPECT_EQ(r.remaining, 1u);
  EXPECT_TRUE(EvalSync(*backend_, rule, "it:ret").allowed);
}

// Burst and quota in one round trip (lua/customer.lua), a flushed script cache included.
TEST_F(RedisBackendIT, ACustomerCheckTakesBurstAndQuotaInOneCall) {
  const Rule burst{.name = "it_cb", .limit = 3, .refill_per_sec = 0.001};
  const Rule quota{.name = "it_cq", .algorithm = Algorithm::kQuota, .limit = 2};
  admin_->del({RedisKey(burst, "it:cc"), RedisKey(quota, "it:cc"), RequestKey(quota, "it:cc", "id-1")});
  FlushScriptsOnEveryMaster();
  const auto check = [&](const Rule& b, const Rule& q, std::string_view id = {}) {
    std::promise<ScriptResult> p;
    backend_->EvalCustomer(b, q, "it:cc", 1, id, [&p](const ScriptResult& r) { p.set_value(r); });
    return p.get_future().get();
  };
  auto r = check(burst, quota, "id-1");
  ASSERT_FALSE(r.redis_error);
  EXPECT_TRUE(r.allowed);
  EXPECT_EQ(r.remaining, 1u);  // the quota's answer
  EXPECT_EQ(r.limit, 2u);
  EXPECT_GT(r.reset_after_ms, 0u);
  EXPECT_TRUE(check(burst, quota, "id-1").replayed);
  EXPECT_TRUE(check(burst, quota).allowed);  // the third burst token, the second unit
  r = check(burst, quota);
  EXPECT_FALSE(r.allowed);
  EXPECT_TRUE(r.burst_denied);
  EXPECT_LT(r.tokens_m, 1000);
  EXPECT_GT(r.retry_after_ms, 0u);
  EXPECT_EQ(admin_->hget(RedisKey(quota, "it:cc"), "used").value_or(""), "2");  // the quota was not asked
  const Rule wider{.name = "it_cb", .limit = 4, .refill_per_sec = 1000};  // tokens again, but no quota left
  std::this_thread::sleep_for(std::chrono::milliseconds(10));
  r = check(wider, quota);
  EXPECT_FALSE(r.allowed);
  EXPECT_FALSE(r.burst_denied);
  EXPECT_EQ(admin_->hget(RedisKey(burst, "it:cc"), "tokens").value_or(""), "4000");  // its burst token went back
}

// Week 5: a node that stops answering surfaces as a timeout (which ResilientBackend may retry),
// within about the timeout, while calls to other nodes go on. A Lua loop keeps one master busy.
TEST_F(RedisBackendIT, ABusyNodeTimesOutAndOnlyItsCallsFail) {
  RedisPPBackend fast(ClusterSeed().first, ClusterSeed().second, std::string(RL_SOURCE_DIR) + "/lua",
                      std::chrono::milliseconds(20));
  const Rule rule{.name = "it_slow", .limit = 1000, .refill_per_sec = 1};
  // Two keys on different masters: the busy one and one of the others.
  const std::string busy = "it:slow";
  std::string other;
  const auto node_of = [this](const std::string& key) {
    return admin_->redis(RedisKey(Rule{.name = "x"}, key), false).command<std::string>("CLUSTER", "MYID");
  };
  for (int i = 0; other.empty(); ++i) {
    if (node_of("it:other" + std::to_string(i)) != node_of(busy)) other = "it:other" + std::to_string(i);
  }
  EvalSync(fast, rule, busy);  // connections and scripts in place before the stall
  EvalSync(fast, rule, other);

  std::chrono::steady_clock::duration stalled{};
  std::thread stall([this, &busy, &stalled] {
    // A counting loop (TIME is frozen inside a script): about 0.3 s of a busy master on this laptop.
    const auto t0 = std::chrono::steady_clock::now();
    admin_->eval<long long>("for i = 1, 100000000 do end return 1", {"{" + busy + "}:spin"}, {});
    stalled = std::chrono::steady_clock::now() - t0;
  });
  std::this_thread::sleep_for(std::chrono::milliseconds(30));  // the script is running
  const auto start = std::chrono::steady_clock::now();
  const auto slow = EvalSync(fast, rule, busy);
  const auto waited = std::chrono::steady_clock::now() - start;
  const auto fine = EvalSync(fast, rule, other);
  stall.join();

  ASSERT_GT(stalled, std::chrono::milliseconds(150)) << "the stall was too short to test a 20 ms timeout";
  EXPECT_TRUE(slow.redis_error);
  EXPECT_TRUE(slow.timed_out);
  EXPECT_LT(waited, stalled / 2);  // gave up long before the node answered
  EXPECT_FALSE(fine.redis_error);
}

TEST_F(RedisBackendIT, HGetAllReadsTheHashAndAMissingKeyIsEmpty) {
  admin_->del("{it:h}:plan");
  admin_->hset("{it:h}:plan", "daily", "2000");
  std::promise<HashResult> p, missing;
  backend_->HGetAll("{it:h}:plan", [&p](const HashResult& r) { p.set_value(r); });
  backend_->HGetAll("{it:none}:plan", [&missing](const HashResult& r) { missing.set_value(r); });
  const auto r = p.get_future().get();
  ASSERT_FALSE(r.redis_error);
  EXPECT_EQ(r.fields.at("daily"), "2000");
  const auto m = missing.get_future().get();
  EXPECT_FALSE(m.redis_error);
  EXPECT_TRUE(m.fields.empty());
}

// A dead cluster must surface as redis_error (the engine applies the failure policy), and never
// park the calling gRPC thread.
TEST(RedisBackendDown, UnreachableClusterReportsErrorsWithoutBlocking) {
  RedisPPBackend backend("127.0.0.1", 1, std::string(RL_SOURCE_DIR) + "/lua");
  for (int i = 0; i < 5; ++i) {
    std::promise<ScriptResult> p;
    const auto start = std::chrono::steady_clock::now();
    backend.Eval(kAllAlgorithms[0], "x", 1, [&p](const ScriptResult& r) { p.set_value(r); });
    EXPECT_LT(std::chrono::steady_clock::now() - start, std::chrono::milliseconds(150)) << "call " << i;
    EXPECT_TRUE(p.get_future().get().redis_error);
  }
  std::promise<HashResult> h;
  backend.HGetAll("{x}:plan", [&h](const HashResult& r) { h.set_value(r); });
  EXPECT_TRUE(h.get_future().get().redis_error);
}

}  // namespace
}  // namespace ratelimiter
