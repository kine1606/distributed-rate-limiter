#include "redis/redispp_backend.h"

#include <openssl/sha.h>

#include <charconv>
#include <chrono>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <utility>
#include <vector>

#include <spdlog/spdlog.h>

#include "ratelimiter/clock.h"
#include "redis/keys.h"
#include "redis/redis_auth.h"

namespace ratelimiter {
namespace {

using Reply = std::vector<long long>;
constexpr double kDayMs = 86'400'000.0;
constexpr std::size_t kMaxArgs = 14;  // customer.lua's

std::string Sha1Hex(const std::string& s) {
  unsigned char digest[SHA_DIGEST_LENGTH];
  SHA1(reinterpret_cast<const unsigned char*>(s.data()), s.size(), digest);
  static constexpr char kHex[] = "0123456789abcdef";
  std::string out;
  for (const unsigned char b : digest) {
    out += kHex[b >> 4];
    out += kHex[b & 15];
  }
  return out;
}

std::string ReadScript(const std::string& path) {
  std::ifstream f(path);
  if (!f) throw std::runtime_error("cannot read " + path);
  std::stringstream ss;
  ss << f.rdbuf();
  return ss.str();
}

// As std::to_string, but the shortest text that reads back as `v`: exact, and without printf (3% of the
// server's CPU on the customer path, perf 2026-12-27).
std::string Number(double v) {
  char buf[32];
  return {buf, std::to_chars(buf, buf + sizeof buf, v).ptr};
}

// Appends ARGV in the order each script expects (contracts in lua/README.md).
void AppendArgs(const Rule& rule, std::uint32_t requested, std::vector<std::string>& out) {
  switch (rule.algorithm) {
    case Algorithm::kTokenBucket: {
      // An idle bucket is full again after capacity / rate, so expiring it then loses nothing
      // (+1 s for rounding). A plan with rate 0 never refills: keep its bucket for a day.
      const double full_after_ms = rule.refill_per_sec > 0 ? rule.limit / rule.refill_per_sec * 1000.0 : kDayMs;
      const auto ttl_ms = static_cast<std::int64_t>(std::ceil(full_after_ms)) + 1000;
      out.push_back(std::to_string(rule.limit));
      out.push_back(Number(rule.refill_per_sec));
      out.push_back(std::to_string(requested));
      out.push_back(std::to_string(ttl_ms));
      return;
    }
    case Algorithm::kSlidingWindow:
    case Algorithm::kFixedWindow:  // both scripts compute their own TTL from the window
      out.push_back(std::to_string(rule.limit));
      out.push_back(std::to_string(rule.window_ms));
      out.push_back(std::to_string(requested));
      return;
    case Algorithm::kQuota: {
      static constexpr std::array<const char*, 3> kPolicy{"hard", "grace", "cap"};  // indexed by Overage
      out.push_back(std::to_string(rule.limit));
      out.push_back(std::to_string(requested));
      out.emplace_back(kPolicy[static_cast<std::size_t>(rule.overage)]);
      out.push_back(std::to_string(rule.overage_extra));
      out.emplace_back(rule.quota_period == QuotaPeriod::kMonth ? "month" : "day");
      out.push_back(std::to_string(rule.boost));
      out.push_back(std::to_string(rule.boost_until_ms));
      out.push_back(std::to_string(rule.topup));
      out.push_back(rule.topup_period);
      out.push_back(std::to_string(rule.anchor));
      return;
    }
  }
}

ScriptResult Parse(Algorithm algorithm, const Reply& v) {
  ScriptResult r;
  // {allowed, used, remaining, reset_after_ms, overage, replayed, limit}; customer.lua answers the token
  // bucket's four values instead when the burst denied.
  r.burst_denied = algorithm == Algorithm::kQuota && v.size() == 4;
  if (algorithm == Algorithm::kQuota && !r.burst_denied) {
    if (v.size() != 7) {
      r.redis_error = true;
      return r;
    }
    r.allowed = v[0] == 1;
    r.remaining = static_cast<std::uint32_t>(v[2]);
    r.reset_after_ms = static_cast<std::uint32_t>(v[3]);
    r.retry_after_ms = r.allowed ? 0 : r.reset_after_ms;
    r.overage = v[4] == 1;
    r.replayed = v[5] == 1;
    r.limit = static_cast<std::uint32_t>(v[6]);
    return r;
  }
  if (v.size() != 3 && v.size() != 4) {  // {allowed, remaining, retry_after_ms}, and a token bucket's milli-tokens
    r.redis_error = true;
    return r;
  }
  r.allowed = v[0] == 1;
  r.remaining = static_cast<std::uint32_t>(v[1]);
  r.retry_after_ms = static_cast<std::uint32_t>(v[2]);
  if (v.size() == 4) r.tokens_m = v[3];
  return r;
}

sw::redis::ConnectionOptions Options(const std::string& host, int port, std::chrono::milliseconds timeout) {
  sw::redis::ConnectionOptions o;
  o.host = host;
  o.port = port;
  o.connect_timeout = timeout;  // no longer than a call: a dead node must fail fast, not on connect
  o.socket_timeout = timeout;   // an idle timeout per connection, not per command: ResilientBackend adds the deadline
  SetRedisAuth(o);
  return o;
}

sw::redis::ConnectionPoolOptions PoolOptions() {
  sw::redis::ConnectionPoolOptions p;  // one connection per master: the spike showed more do not help
  p.wait_timeout = std::chrono::milliseconds(100);  // never park a caller indefinitely on a broken pool
  return p;
}

}  // namespace

std::string CustomerScript(const std::string& lua_dir) {
  std::string out;
  for (const char* name : {"token_bucket", "quota", "return_lease"}) {
    out += std::string("local function ") + name + "(KEYS, ARGV)\n" + ReadScript(lua_dir + "/" + name + ".lua") + "\nend\n";
  }
  return out + ReadScript(lua_dir + "/customer.lua");
}

std::array<RedisPPBackend::Script, 6> RedisPPBackend::LoadScripts(const std::string& lua_dir) {
  static constexpr std::array<const char*, 5> kFiles{"token_bucket.lua", "sliding_window.lua", "fixed_window.lua",
                                                     "quota.lua", "return_lease.lua"};  // indexed as scripts_
  std::array<RedisPPBackend::Script, 6> out;
  for (std::size_t i = 0; i < kFiles.size(); ++i) out[i].source = ReadScript(lua_dir + "/" + kFiles[i]);
  out[kCustomerScript].source = CustomerScript(lua_dir);
  for (Script& s : out) s.sha = Sha1Hex(s.source);
  return out;
}

struct RedisPPBackend::Call {
  std::vector<std::string> keys;  // the first routes the call; all share its hash tag
  std::vector<std::string> args;
  Algorithm algorithm{};  // shapes the reply
  std::size_t script = 0;  // index into scripts_ (and RedisMetrics::kCall)
  ScriptCallback done;
  std::int64_t start_ns = 0;  // first send, for the latency metric
  bool rerouted = false;      // sent again after a failover once already
};

RedisPPBackend::RedisPPBackend(const std::string& host, int port, const std::string& lua_dir,
                               std::chrono::milliseconds timeout, RedisMetrics* metrics)
    : scripts_(LoadScripts(lua_dir)), metrics_(metrics), cluster_(Options(host, port, timeout), PoolOptions()) {
  // The slot map loads in the background. A routed call waits for it, so the first scripts, which
  // go straight to a key's node, are not sent to the seed node by mistake.
  auto ready = cluster_.exists("{rl}:startup");
  try {
    if (ready.wait_for(std::chrono::seconds(2)) != std::future_status::ready) throw std::runtime_error("timeout");
    ready.get();
    spdlog::info("redis cluster at {}:{} ready", host, port);
  } catch (const std::exception& e) {
    down_ = true;
    spdlog::error("redis cluster at {}:{} not answering at start: {}", host, port, e.what());
  }
}

void RedisPPBackend::Eval(const Rule& rule, std::string_view key, std::uint32_t requested,
                          std::string_view request_id, ScriptCallback done) {
  auto c = std::make_shared<Call>();
  c->keys.reserve(2);
  c->keys.push_back(RedisKey(rule, key));
  if (rule.algorithm == Algorithm::kQuota && !request_id.empty()) c->keys.push_back(RequestKey(rule, key, request_id));
  c->args.reserve(kMaxArgs);
  AppendArgs(rule, requested, c->args);
  c->algorithm = rule.algorithm;
  c->script = static_cast<std::size_t>(rule.algorithm);
  c->done = std::move(done);
  Send(c, false);
}

void RedisPPBackend::EvalCustomer(const Rule& burst, const Rule& quota, std::string_view key, std::uint32_t cost,
                                  std::string_view request_id, ScriptCallback done) {
  auto c = std::make_shared<Call>();
  c->keys.reserve(3);
  c->keys.push_back(RedisKey(burst, key));
  c->keys.push_back(RedisKey(quota, key));
  if (!request_id.empty()) c->keys.push_back(RequestKey(quota, key, request_id));
  c->args.reserve(kMaxArgs);
  AppendArgs(burst, cost, c->args);
  AppendArgs(quota, cost, c->args);
  c->algorithm = Algorithm::kQuota;
  c->script = kCustomerScript;
  c->done = std::move(done);
  Send(c, false);
}

void RedisPPBackend::Return(const Rule& rule, std::string_view key, std::uint32_t tokens, ScriptCallback done) {
  Send(std::make_shared<Call>(Call{{RedisKey(rule, key)}, {std::to_string(rule.limit), std::to_string(tokens)},
                                   Algorithm::kTokenBucket, kReturnScript, std::move(done)}),
       false);
}

void RedisPPBackend::Send(const std::shared_ptr<Call>& c, bool with_source) {
  const Script& script = scripts_[c->script];
  if (metrics_ != nullptr && c->start_ns == 0) c->start_ns = SteadyNowNs();
  auto on_reply = [this, c, with_source](sw::redis::Future<Reply>&& f) {
    ScriptResult r;
    try {
      r = Parse(c->algorithm, f.get());
    } catch (const sw::redis::ReplyError& e) {
      // A restarted or promoted node has no scripts: EVAL runs this one and caches it there.
      if (!with_source && std::string_view(e.what()).starts_with("NOSCRIPT")) {
        Send(c, true);
        return;
      }
      if (dynamic_cast<const sw::redis::RedirectionError*>(&e) != nullptr && Reroute(c, with_source, false)) return;
      Fail(*c, e.what(), false, true);
      return;
    } catch (const sw::redis::TimeoutError& e) {
      Fail(*c, e.what(), true);
      return;
    } catch (const std::exception& e) {  // connection lost or refused: the node may have failed over
      if (Reroute(c, with_source, true)) return;
      Fail(*c, e.what());
      return;
    }
    if (r.redis_error) {
      Fail(*c, "unexpected script reply");
      return;
    }
    Health(true, {});
    if (metrics_ != nullptr) metrics_->latency[c->script].Observe(SteadyNowNs() - c->start_ns);
    c->done(r);
  };
  try {
    // AsyncRedisCluster has no routed callback EVALSHA, so a script goes straight to the node the
    // slot map names for its key. After a failover that node is gone or answers MOVED: Reroute.
    auto node = cluster_.redis(c->keys.front(), false);
    if (with_source) {
      node.eval<Reply>(script.source, c->keys.begin(), c->keys.end(), c->args.begin(), c->args.end(),
                       std::move(on_reply));
    } else {
      node.evalsha<Reply>(script.sha, c->keys.begin(), c->keys.end(), c->args.begin(), c->args.end(),
                          std::move(on_reply));
    }
  } catch (const std::exception& e) {  // no usable connection to that node
    if (!Reroute(c, with_source, false)) Fail(*c, e.what());  // never sent
  }
}

// Once per call: a routed command for the key makes redis-plus-plus follow the redirect or the
// failed node and refresh its slot map, and the script is then sent again, to the node now named.
// A redirect or a call never sent did not run; a lost connection may have run it, so a quota
// script is not sent again then (it could count twice, as for ResilientBackend's retries).
bool RedisPPBackend::Reroute(const std::shared_ptr<Call>& c, bool with_source, bool may_have_run) {
  if (c->rerouted || (may_have_run && c->algorithm == Algorithm::kQuota)) return false;
  c->rerouted = true;
  if (metrics_ != nullptr) metrics_->reroutes.Add();
  try {
    cluster_.command<long long>("EXISTS", c->keys.front(), [this, c, with_source](sw::redis::Future<long long>&& f) {
      try {
        f.get();
      } catch (const std::exception&) {  // only the refreshed map matters; the resend reports errors
      }
      Send(c, with_source);
    });
    return true;
  } catch (const std::exception&) {
    return false;
  }
}

void RedisPPBackend::HGetAll(std::string key, HashCallback done) {
  using Fields = std::unordered_map<std::string, std::string>;
  // Shared so `done` survives a call that throws after taking the lambda.
  auto shared_done = std::make_shared<HashCallback>(std::move(done));
  const std::int64_t start = metrics_ != nullptr ? SteadyNowNs() : 0;
  try {
    cluster_.hgetall<Fields>(key, [this, shared_done, start](sw::redis::Future<Fields>&& f) {
      HashResult r;
      try {
        r.fields = f.get();
        Health(true, {});
        if (metrics_ != nullptr) metrics_->latency[6].Observe(SteadyNowNs() - start);  // kCall: hgetall
      } catch (const std::exception& e) {
        Health(false, e.what());
        r.redis_error = true;
        r.timed_out = dynamic_cast<const sw::redis::TimeoutError*>(&e) != nullptr;
        if (metrics_ != nullptr) (r.timed_out ? metrics_->timeouts : metrics_->other_errors).Add();
      }
      (*shared_done)(r);
    });
  } catch (const std::exception& e) {
    Health(false, e.what());
    HashResult r;
    r.redis_error = true;
    (*shared_done)(r);
  }
}

void RedisPPBackend::Fail(Call& c, std::string_view why, bool timed_out, bool reply_error) {
  Health(false, why);
  ScriptResult r;
  r.redis_error = true;
  r.timed_out = timed_out;
  r.reply_error = reply_error;
  if (metrics_ != nullptr) (timed_out ? metrics_->timeouts : reply_error ? metrics_->reply_errors : metrics_->other_errors).Add();
  c.done(r);
}

// Logs when Redis goes from answering to failing and back, never per call.
void RedisPPBackend::Health(bool ok, std::string_view why) {
  if (down_.load(std::memory_order_relaxed) != ok) return;  // no change
  if (down_.exchange(!ok, std::memory_order_relaxed) != ok) return;  // another thread logged it
  if (ok) {
    spdlog::info("redis cluster answering again");
  } else {
    spdlog::error("redis cluster call failed: {}", why);
  }
}

}  // namespace ratelimiter
