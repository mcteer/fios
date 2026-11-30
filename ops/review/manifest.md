# Static analysis candidate

Semgrep Community Edition 1.187.0 uses the publisher's arm64 manifest
`sha256:73ea286a4821d38bd3d892f4a99e13e3688256b9af71bc5fb15b64dae0fe4aa3`.
The local build adds the reviewed rules and scanner entry point and pins the
Alpine libexpat security update to `2.11.0-r0`. The CLI
repository is LGPL-2.1. The tag, base manifest and derivative build ID have
separate identities. A qualification record must identify the exact derivative
image and rules. The initial coverage is explicit certificate-verification
opt-out in Python requests and Node HTTPS.

Run by local image ID with pulling disabled. Use no network, mounts, retained
container logs or repository configuration. Review the full image inventory
and applicable advisories and pin the final accepted derivative before
promotion. To withdraw the scanner, close review admission, settle its active
operations, then remove the retired image by its recorded identity.

The Mini trial used image
`sha256:bb24ad76bed223e0951fd096350779dae01501022cad8a55d7755f7fdc6a98ea`
(arm64, 1,661,143,302 bytes). It uses that local image ID, a read-only root
filesystem and no network.

The running image contained 62 Alpine packages. SHA-256 of the sorted
Python list representation of the `apk info -v` output lines is
`64e52c81d68a323dd0692121ea7fa9782d2d840d8df708d41f4c64f29b23a025`.

[Publisher release](https://github.com/semgrep/semgrep/releases/tag/v1.187.0) · [License](https://github.com/semgrep/semgrep/blob/v1.187.0/LICENSE) · [Metrics](https://docs.semgrep.dev/metrics) · [Alpine advisory database](https://secdb.alpinelinux.org/)
