# Build individual targets with BuildKit. No package installation at pod startup.
FROM scratch AS brotli-amd64
ADD --checksum=sha256:db46824c60fee46aff3cc0be3e5f736bc606cae669b1fb17516a41e8073251a9 https://deb.debian.org/debian/pool/main/b/brotli/libbrotli1_1.1.0-2+deb13u1_amd64.deb /brotli.deb

FROM scratch AS brotli-arm64
ADD --checksum=sha256:a8caceeddd3a407888234ef488e0a773299e05fac703c8695166a0a9bc86587f https://deb.debian.org/debian/pool/main/b/brotli/libbrotli1_1.1.0-2+deb13u1_arm64.deb /brotli.deb

FROM brotli-${TARGETARCH} AS brotli

# Keep the reviewed Synapse release and its MatrixRTC behaviour. This base
# stores the library's control record in status.d, outside the main dpkg DB.
FROM matrixdotorg/synapse:v1.158.0@sha256:5f868df1f5772907c6dbe973a9b69ab530a5d6bb317c011a3788f7ad78eb1292 AS synapse
RUN --mount=from=brotli,source=/brotli.deb,target=/brotli.deb \
    test "$(dpkg-deb -f /brotli.deb Architecture)" = "$(dpkg --print-architecture)" && \
    test -f /var/lib/dpkg/status.d/libbrotli1 && \
    dpkg-deb -x /brotli.deb / && \
    dpkg-deb -f /brotli.deb > /var/lib/dpkg/status.d/libbrotli1 && \
    grep -Fx 'Version: 1.1.0-2+deb13u1' /var/lib/dpkg/status.d/libbrotli1 && \
    python -c 'import ctypes, synapse; ctypes.CDLL("libbrotlidec.so.1")'

# The only reverse dependency of both libraries in this image is libcurl4.
# The chart uses the local ZooKeeper CLI and TCP probes.
FROM signoz/zookeeper:3.7.1@sha256:fcc4a3288154ccaa3bdb5ae6dc10180c084d29a8a6a26b62ac8e30a8940dc2e6 AS zookeeper
USER 0
RUN dpkg --purge curl libcurl4 libbrotli1 libnghttp2-14 && \
    test -z "$(find /usr/lib -name 'libbrotli*.so*' -o -name 'libnghttp2.so*')"
USER 1001

FROM registry.k8s.io/ingress-nginx/controller:v1.14.5@sha256:af3312d040dbe8d503001a1094b248e8be372f70f317a4bc35f81fb312bff3a8 AS controller
USER root
RUN apk add --no-cache --upgrade 'brotli-libs>=1.2.1-r0' && \
    apk info --exists 'brotli-libs>=1.2.1-r0'
USER www-data
RUN nginx -v && /nginx-ingress-controller --version

# Separate Helm release. Keep the existing application and TOTP changes.
FROM ghcr.io/openresilienceinitiative/infisical:v0.158.0-totp-v2@sha256:87e8d3cce3a44c3c15ad0f23e0f894489d30402e85b0fa01d212b08efa7a5e0a AS infisical
USER root
RUN --mount=from=brotli,source=/brotli.deb,target=/brotli.deb \
    dpkg -i /brotli.deb && \
    dpkg --purge openssh-client && \
    test "$(dpkg-query -W -f='${Version}' libbrotli1)" = '1.1.0-2+deb13u1' && \
    ! command -v ssh
USER non-root-user
