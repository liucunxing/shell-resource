FROM nginx:1.31.11-alpine3.24-slim@sha256:16e1ee2677b0d3bd86f318c5d92e53e77fd84ee60a51313f712b805367059865

# Retain the official envsubst entrypoint and host-network TLS listener.
RUN apk upgrade --no-cache && apk add --no-cache 'busybox>=1.37.0-r35' 'zlib>=1.4-r0' \
    && nginx -v 2>&1 | grep -F 'nginx/1.31.11'
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD wget -q -O /dev/null --header='Host:resource.digitalshell.com.cn' http://127.0.0.1/nginx-health || exit 1
