# Kernel feasibility artifact

The Mini probe selects Kata Containers 3.32.0 arm64 using the archive digest
documented by Apple. The archive is 696,573,576 bytes.

- Archive SHA-256 `8736c054d9223974735394f822000823baef509e1c33405ec798240fa9b6e4b5`
- Kernel path `opt/kata/share/kata-containers/vmlinux-6.18.35-197-debug`
- Kernel SHA-256 `fb2cfb79eb1ae19447a85d75682d7fa5cfec97e24beb2609a492b806e8072c8d`
- Kernel size 30,423,552 bytes. Linux kernel licensing is GPL-2.0-only with the syscall exception where applicable.

The diskless probe uses ad hoc signing with Apple's virtualization entitlement.
Run `python3 -B tests/macos/probe_code_sandbox.py PATH_TO_VERIFIED_ARCHIVE` on
the Mini. It verifies and extracts only the exact kernel member, boots it
with no writable disk or network devices and stops the VM. It deletes its
temporary files on exit. Record the separate service-identity run, signed
runtime and guest image provenance, runtime versions and advisory assessment
before accepting a workload image.

[Apple kernel pin](https://github.com/apple/container/blob/main/docs/container-system-config.md#kernel) · [Kata release](https://github.com/kata-containers/kata-containers/releases/tag/3.32.0) · [Virtualization entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.virtualization)

## Workload guest candidate

The guest build uses Alpine 3.24.4 arm64 manifest
`sha256:1829893486be257df5049ab3b7fc95afbd0fc09d89803cbc580bda1ba5386b29`.
The Alpine package index identified Python 3.14.10-r2 (PSF-2.0), Node.js
24.22.3-r0 (MIT) and e2fsprogs 1.47.4-r0 (build stage). Package acquisition
happens only in the build. The VM consumes a 192 MiB read-only root image and
a separate read-only input disk carrying the exact test intent. The guest
supervisor drops privileges for both test adapters while keeping completion
on its own port. Remove the exported image after an isolated trial.
The trial root image SHA-256 is
`0ed6b361edc2b5455eea799f02ac251975a6efce0bfcf190f8f23a54e9e66f80`.
The build pins Alpine advisory fixes for `libcrypto3` and `libssl3` at
`3.5.9-r1` and `zlib` at `1.4-r0`. Before accepting a deployment, pin the
artifact inventory and launcher produced for the exact Studio and record
its startup, containment and cleanup evidence. To replace a release, close
its admission and wait for verified disposal before removing the retired
artifacts by digest.

The running guest contained 45 Alpine packages. SHA-256 of the sorted
Python list representation of `(package, version)` pairs is
`1d9a63d98066ad52590456872b9f4cf54bd1f5eaa12e5d008db24f4ea8d4193f`.
Both Studio trials used the checked Kata kernel and this exact guest digest.
The launcher was signed and verified on the host as part of each trial.

[Alpine release branches](https://www.alpinelinux.org/releases/) · [Alpine package archive](https://dl-cdn.alpinelinux.org/alpine/v3.24/main/aarch64/)
