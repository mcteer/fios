FROM python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d

# The default-deny policy is installed before the reader drops all capabilities.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends nftables=1.0.6-2+deb12u2 \
       libnftables1=1.0.6-2+deb12u2 libjansson4=2.14-2 libmnl0=1.0.4-3 \
       libnftnl11=1.2.4-2 libxtables12=1.8.9-2 libbsd0=0.11.7-2 libedit2=3.1-20221030-2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY reader.py start.sh egress.nft ./
ENTRYPOINT ["/bin/sh", "/app/start.sh"]
