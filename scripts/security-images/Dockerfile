# Use the signed Debian 13 indexes for the target architecture. Refresh with
# --no-cache on the scheduled build. Keep the packages out of the final layers.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS packages
WORKDIR /packages
RUN apt-get update -o APT::Update::Error-Mode=any && \
    apt-get download libbrotli1 libnghttp2-14 perl-base

FROM packages AS infisical-packages
RUN apt-get download libperl5.40 perl perl-modules-5.40

# Synapse uses both dpkg and per-library Debian control records. Replace
# each extracted library and its own control record together.
FROM matrixdotorg/synapse:v1.158.0@sha256:5f868df1f5772907c6dbe973a9b69ab530a5d6bb317c011a3788f7ad78eb1292 AS synapse
RUN --mount=from=packages,source=/packages,target=/packages \
    set -eu; \
    dpkg -i /packages/perl-base_*.deb; \
    for name in libbrotli1 libnghttp2-14; do \
        set -- /packages/"${name}"_*.deb; \
        test "$#" -eq 1; \
        test "$(dpkg-deb -f "$1" Architecture)" = "$(dpkg --print-architecture)"; \
        test -f "/var/lib/dpkg/status.d/$name"; \
        dpkg-deb -x "$1" /; \
        dpkg-deb -f "$1" > "/var/lib/dpkg/status.d/$name"; \
    done; \
    python -c 'import ctypes, synapse; ctypes.CDLL("libbrotlidec.so.1"); ctypes.CDLL("libnghttp2.so.14")'

# Retain the SigNoz-compatible server, JVM, scripts, licenses and data
# layout. Leave the unsupported Debian 11 userspace behind.
FROM signoz/zookeeper:3.7.1@sha256:fcc4a3288154ccaa3bdb5ae6dc10180c084d29a8a6a26b62ac8e30a8940dc2e6 AS zookeeper-source
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS zookeeper
RUN apt-get update -o APT::Update::Error-Mode=any && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates netcat-openbsd openssl procps tzdata xmlstarlet perl-base && \
    rm -rf /var/lib/apt/lists/* && \
    ln -s /opt/bitnami/scripts/zookeeper/entrypoint.sh /entrypoint.sh && \
    ln -s /opt/bitnami/scripts/zookeeper/run.sh /run.sh
COPY --from=zookeeper-source /opt/bitnami /opt/bitnami
COPY --from=zookeeper-source /bitnami /bitnami
ENV PATH="/opt/bitnami/common/bin:/opt/bitnami/java/bin:/opt/bitnami/zookeeper/bin:${PATH}" \
    HOME=/ OS_FLAVOUR=debian-13 OS_NAME=linux APP_VERSION=3.7.1 BITNAMI_APP_NAME=zookeeper
ARG TARGETARCH
ENV OS_ARCH=${TARGETARCH}
EXPOSE 2181 2888 3888 8080
USER 1001
ENTRYPOINT ["/opt/bitnami/scripts/zookeeper/entrypoint.sh"]
CMD ["/opt/bitnami/scripts/zookeeper/run.sh"]

FROM registry.k8s.io/ingress-nginx/controller:v1.14.5@sha256:af3312d040dbe8d503001a1094b248e8be372f70f317a4bc35f81fb312bff3a8 AS controller
USER root
# Apply all security rebuilds within the controller's Alpine branch.
RUN apk upgrade --no-cache && \
    apk add --no-cache --upgrade 'brotli-libs>=1.2.1-r0' && \
    apk info --exists 'brotli-libs>=1.2.1-r0'
USER www-data
RUN nginx -v && /nginx-ingress-controller --version

# Separate Helm release. Keep the existing application and TOTP changes.
FROM ghcr.io/openresilienceinitiative/infisical:v0.158.0-totp-v2@sha256:87e8d3cce3a44c3c15ad0f23e0f894489d30402e85b0fa01d212b08efa7a5e0a AS infisical
USER root
# Drop the development headers and the build-only tools that require
# them. Keep the Samba runtime and its libraries for SMB integrations.
RUN --mount=from=infisical-packages,source=/packages,target=/packages \
    dpkg -i /packages/*.deb && \
    apt-get purge -y linux-libc-dev openssh-client && \
    command -v smbclient && ! command -v ssh
USER non-root-user
