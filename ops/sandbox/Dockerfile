FROM alpine@sha256:1829893486be257df5049ab3b7fc95afbd0fc09d89803cbc580bda1ba5386b29 AS guest
RUN apk add --no-cache --upgrade python3=3.14.10-r2 nodejs=24.22.3-r0 \
    libcrypto3=3.5.9-r1 libssl3=3.5.9-r1 zlib=1.4-r0
COPY guest/ /opt/fios/
RUN chmod 0555 /opt/fios/init && chmod 0444 /opt/fios/*.py /opt/fios/*.cjs

FROM alpine@sha256:1829893486be257df5049ab3b7fc95afbd0fc09d89803cbc580bda1ba5386b29 AS builder
RUN apk add --no-cache e2fsprogs=1.47.4-r0
COPY --from=guest / /guest/
RUN truncate -s 192M /guest.ext4 && mkfs.ext4 -q -F -m 0 -d /guest /guest.ext4

FROM scratch
COPY --from=builder /guest.ext4 /guest.ext4
