-- Each accepted request occupies one slot for the next 60 seconds.
local quota = ngx.shared.waf_quota
local client = ngx.var.binary_remote_addr
for slot = 1, 20 do
    local taken, err = quota:safe_add(client .. string.char(slot), true, 60)
    if taken then
        return
    end
    if err ~= "exists" then
        ngx.log(ngx.ERR, "WAF quota storage: ", err)
        return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
    end
end

ngx.header["Retry-After"] = "60"
return ngx.exit(ngx.HTTP_TOO_MANY_REQUESTS)
