local redis = require "nginx.redis"
local limit, window = 10, 60

-- Both frontends count the same rolling window using the Redis clock.
local reserve = [[
    local now = redis.call('TIME')
    local ms = now[1] * 1000 + math.floor(now[2] / 1000)
    local seconds = tonumber(ARGV[1])
    redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ms - seconds * 1000)
    if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
    redis.call('ZADD', KEYS[1], ms, ARGV[3])
    redis.call('EXPIRE', KEYS[1], seconds)
    return 1
]]

local function shared_quota()
    local password = os.getenv("REDIS_WAF_PASSWORD")
    if not password then return nil, "missing Redis password" end

    local db = redis:new()
    db:set_timeout(150)
    local connected, err = db:connect(os.getenv("REDIS_HOST") or "10.10.2.4", 6379)
    if not connected then return nil, err end
    if db:get_reused_times() == 0 then
        local ok, err = db:auth("waf", password)
        if not ok then return nil, err end
    end
    local allowed, err = db:eval(reserve, 1, "waf:" .. ngx.var.remote_addr,
                                 window, limit, ngx.var.request_id)
    if allowed then db:set_keepalive(10000, 16) end
    return allowed, err
end

-- Only a confirmed reservation in the shared window admits a request.
local allowed, err = shared_quota()
if allowed == 0 then
    ngx.header["Retry-After"] = tostring(window)
    return ngx.exit(ngx.HTTP_TOO_MANY_REQUESTS)
end
if allowed ~= 1 then
    ngx.log(ngx.ERR, "WAF quota storage: ", err or "unexpected response")
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end
