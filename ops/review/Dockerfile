FROM semgrep/semgrep@sha256:73ea286a4821d38bd3d892f4a99e13e3688256b9af71bc5fb15b64dae0fe4aa3
USER 0:0
RUN apk add --no-cache --upgrade libexpat=2.11.0-r0
COPY rules.yml scan.py /opt/fios/
WORKDIR /tmp
USER 65532:65532
ENV HOME=/tmp SEMGREP_SEND_METRICS=off SEMGREP_ENABLE_VERSION_CHECK=0
ENTRYPOINT ["python3", "-I", "-B", "/opt/fios/scan.py"]
