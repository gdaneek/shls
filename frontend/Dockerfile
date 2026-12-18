FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      nginx libnginx-mod-http-modsecurity libnginx-mod-http-lua curl netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*
COPY nginx.conf /etc/nginx/nginx.conf
COPY api-upstream.conf site.conf /etc/nginx/mini-checkers/
COPY waf/ /etc/nginx/mini-checkers/waf/
COPY access/ /etc/nginx/mini-checkers/access/
COPY index.html style.css app.js staff.js /usr/share/nginx/html/
COPY fonts/ /usr/share/nginx/html/fonts/

USER 101:101
EXPOSE 8080
ENTRYPOINT ["nginx", "-g", "daemon off;"]
