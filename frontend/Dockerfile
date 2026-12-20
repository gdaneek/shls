FROM debian:bookworm-slim

# The Redis client is pure Lua. Extract it without installing all of nginx-extras.
RUN apt-get update && apt-get install -y --no-install-recommends \
      nginx libnginx-mod-http-modsecurity libnginx-mod-http-lua curl netcat-openbsd \
    && cd /tmp && apt-get download lua-nginx-redis \
    && dpkg-deb -x lua-nginx-redis*.deb / \
    && rm -rf lua-nginx-redis*.deb /var/lib/apt/lists/*
COPY nginx.conf /etc/nginx/nginx.conf
COPY api-upstream.conf site.conf proxy.conf /etc/nginx/mini-checkers/
COPY waf/ /etc/nginx/mini-checkers/waf/
COPY access/ /etc/nginx/mini-checkers/access/
COPY index.html style.css replay.js app.js admin.html admin.css admin.js /usr/share/nginx/html/
COPY fonts/ /usr/share/nginx/html/fonts/
# Keep the board and the subsequent admin sign-in within the shared WAF quota.
RUN cd /usr/share/nginx/html && for font in fonts/*.woff2; do \
      sed -i "s|/$font|data:font/woff2;base64,$(base64 -w0 "$font")|" style.css || exit 1; \
    done

USER 101:101
EXPOSE 8080
ENTRYPOINT ["nginx", "-g", "daemon off;"]
