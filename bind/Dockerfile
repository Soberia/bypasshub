ARG VERSION=9.20.24

FROM ubuntu:rolling
ARG VERSION
LABEL org.opencontainers.image.title=BIND
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        bind9="1:$VERSION-*" \
        bind9-dnsutils="1:$VERSION-*" \
        iptables && \
    apt-get clean && \
    #
    ln -s /tmp/bind /run/named;

USER bind
COPY --chmod=755 *.sh /usr/local/sbin/
ENTRYPOINT ["entrypoint.sh"]
