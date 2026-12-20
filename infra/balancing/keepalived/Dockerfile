FROM alpine:3.23
RUN apk add --no-cache keepalived
COPY keepalived.conf /etc/keepalived/keepalived.conf
ENTRYPOINT ["keepalived", "--dont-fork", "--log-console", "--vrrp", "--config-id"]
