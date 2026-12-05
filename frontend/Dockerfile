FROM nginx:1.28-alpine

RUN command -v curl >/dev/null || apk add --no-cache curl
COPY nginx.conf /etc/nginx/nginx.conf
COPY api-upstream.conf /etc/nginx/mini-checkers/api-upstream.conf
COPY access/ /etc/nginx/mini-checkers/access/
COPY index.html style.css app.js /usr/share/nginx/html/

USER 101:101
EXPOSE 8080
ENTRYPOINT ["nginx", "-g", "daemon off;"]
