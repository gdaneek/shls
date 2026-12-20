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
    if not password then return nil end

    local db = redis:new()
    db:set_timeout(150)
    if not db:connect(os.getenv("REDIS_HOST") or "10.10.2.4", 6379) then return nil end
    if db:get_reused_times() == 0 then
        local ok, err = db:auth("waf", password)
        if not ok then return ok, err end
    end
    local allowed, err = db:eval(reserve, 1, "waf:" .. ngx.var.remote_addr,
                                 window, limit, ngx.var.request_id)
    if allowed then db:set_keepalive(10000, 16) end
    if err and err:find("^OOM ") then return nil end
    return allowed, err
end

local function local_quota()
    local quota = ngx.shared.waf_quota
    local client = ngx.var.binary_remote_addr
    for slot = 1, limit do
        local taken, err = quota:safe_add(client .. string.char(slot), true, window)
        if taken then return 1 end
        if err ~= "exists" then return false, err end
    end
    return 0
end

local allowed, err = shared_quota()
if allowed == nil then
    allowed, err = local_quota()
elseif allowed == 1 then
    -- Retain requests served here so an outage does not grant a fresh local quota.
    local_quota()
end

if allowed == false then
    ngx.log(ngx.ERR, "WAF quota storage: ", err)
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end
if allowed == 0 then
    ngx.header["Retry-After"] = tostring(window)
    return ngx.exit(ngx.HTTP_TOO_MANY_REQUESTS)
end
