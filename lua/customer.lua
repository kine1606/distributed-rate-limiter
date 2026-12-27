-- One API call of a customer in one round trip: the burst bucket, then the quota, and the burst
-- tokens back when the quota denies (CompositeCore's steps 3 and 5, atomic together).
--
-- KEYS[1]     the burst bucket, e.g. {cust:42}:burst:tb
-- KEYS[2..3]  quota.lua's keys (the stored answer is optional), same hash tag
-- ARGV[1..4]  token_bucket.lua's: capacity, refill_per_sec, cost, ttl_ms
-- ARGV[5..14] quota.lua's
-- Returns: token_bucket.lua's reply (4 values) when the burst denies, else quota.lua's (7 values)
--
-- token_bucket, quota and return_lease are the scripts of those names: the backend puts each file in
-- front of this one as a local function of (KEYS, ARGV), so every rule stays written once
-- (CustomerScript, src/redis/redispp_backend.cc).

local burst = token_bucket({ KEYS[1] }, { ARGV[1], ARGV[2], ARGV[3], ARGV[4] })
if burst[1] == 0 then return burst end
local answer = quota({ KEYS[2], KEYS[3] }, { unpack(ARGV, 5) })
if answer[1] == 0 then return_lease({ KEYS[1] }, { ARGV[1], ARGV[3] }) end
return answer
