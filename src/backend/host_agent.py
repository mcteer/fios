"""Sample native macOS telemetry into a local directory."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import time

from .inventory import NODES, OBSERVATIONS, active_artifact, valid_sample

_previous_cpu = None
_previous_link = None


def cpu_busy():
    global _previous_cpu
    mach = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    mach.mach_host_self.restype = ctypes.c_uint
    mach.host_statistics.argtypes = (ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_uint),
                                    ctypes.POINTER(ctypes.c_uint))
    mach.mach_port_deallocate.argtypes = (ctypes.c_uint, ctypes.c_uint)
    host = mach.mach_host_self()
    ticks = (ctypes.c_uint * 4)()
    count = ctypes.c_uint(len(ticks))
    try:
        if mach.host_statistics(host, 3, ticks, ctypes.byref(count)) or count.value != len(ticks):
            return None
    finally:
        mach.mach_port_deallocate(ctypes.c_uint.in_dll(mach, "mach_task_self_").value, host)
    previous, _previous_cpu = _previous_cpu, tuple(ticks)
    if previous is None:
        return None
    elapsed = [(new - old) % 2**32 for new, old in zip(ticks, previous)]
    total = sum(elapsed)
    # Darwin reports user, system, idle and nice ticks.
    return round(100 * (total - elapsed[2]) / total, 1) if total else None


def link_stats():
    global _previous_link
    text = subprocess.check_output(["/usr/sbin/netstat", "-ibnI", "en5"], timeout=1, text=True)
    lines = [line.split() for line in text.splitlines() if line.strip()]
    fields = next((dict(zip(lines[0], row)) for row in lines[1:] if row[2:3] and row[2].startswith("<Link#")), {})
    if not all(fields.get(key, "").isdigit() for key in ("Ibytes", "Obytes", "Ierrs", "Oerrs")):
        return {}
    rx, tx, failures = int(fields["Ibytes"]), int(fields["Obytes"]), int(fields["Ierrs"]) + int(fields["Oerrs"])
    now = time.monotonic()
    previous, _previous_link = _previous_link, (now, rx, tx)
    result = {"link_errors": failures}
    if previous and now > previous[0] and rx >= previous[1] and tx >= previous[2]:
        for key, value, index in (("link_rx_bytes_s", rx, 1), ("link_tx_bytes_s", tx, 2)):
            result[key] = int((value - previous[index]) / (now - previous[0]))
    return result


def memory_used_bytes(stats):
    """Calculate occupied memory from macOS anonymous, wired and compressed pages."""
    size = re.search(r"page size of ([0-9]+) bytes", stats)
    fields = ("Anonymous pages", "Pages purgeable", "Pages wired down", "Pages occupied by compressor")
    pages = dict(re.findall(r"^([^:\n]+):[ \t]*([0-9]+)\.$", stats, re.MULTILINE))
    if not size or not all(field in pages for field in fields):
        return None
    anonymous, purgeable, wired, compressed = (int(pages[field]) for field in fields)
    return (max(0, anonymous - purgeable) + wired + compressed) * int(size[1])


def observe(node):
    if platform.system() != "Darwin":
        raise ValueError("Run the host agent natively on macOS.")
    memory = subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=3, text=True,
    )
    total = int(memory)
    try:
        stats = subprocess.check_output(["/usr/bin/vm_stat"], timeout=1, text=True)
        used = memory_used_bytes(stats)
    except (OSError, ValueError, subprocess.SubprocessError):
        used = None
    sample = dict(version=1, node=node, sampled_at=int(time.time()),
                  memory_bytes=total, logical_cpus=os.cpu_count(), load_1m=round(os.getloadavg()[0], 2))
    if used is not None and 0 <= used <= total:
        sample["memory_used_bytes"] = used
    try:
        busy = cpu_busy()
        if busy is not None:
            sample["cpu_busy_pct"] = busy
    except (OSError, ValueError, AttributeError):
        pass
    try:
        disk = os.statvfs("/System/Volumes/Data")
        sample.update(disk_free_bytes=disk.f_bavail * disk.f_frsize,
                      disk_total_bytes=disk.f_blocks * disk.f_frsize)
    except OSError:
        pass
    try:
        swap = subprocess.check_output(["/usr/sbin/sysctl", "-n", "vm.swapusage"], timeout=1, text=True)
        reading = re.search(r"\bused\s*=\s*([0-9.]+)([KMGT])", swap)
        if reading:
            sample["swap_used_bytes"] = round(float(reading[1]) * 1024 ** ("KMGT".index(reading[2]) + 1))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if node != "fios-core":
        try:
            sample.update(link_stats())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return sample


def publish(directory, sample):
    node = sample["node"]
    if node not in NODES or not valid_sample(sample, node, int(time.time())):
        raise ValueError("Cannot publish invalid host observation")
    publish_document(directory, f"{node}.json", sample)


def publish_document(directory, filename, sample):
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        directory.mkdir(mode=0o711)
    except FileExistsError:
        if not directory.is_dir():
            raise
    else:
        # A restrictive umask still permits the container to open known files.
        directory.chmod(0o711)
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump(sample, tmp, allow_nan=False)
            tmp.write("\n")
            tmp.flush()
            # The container's unprivileged UID shares only this directory.
            os.fchmod(tmp.fileno(), 0o644)
            os.replace(path, directory / filename)
        finally:
            path.unlink(missing_ok=True)


def attest_readiness():
    value = os.environ.get("FIOS_NATIVE_READY")
    if value:
        from .enrollment import private_path

        path = Path(value)
        private_path(path.parent, directory=True)
        publish_document(path.parent, path.name, {
            "artifact": os.environ["FIOS_ACTIVE_ARTIFACT"], "runtime": os.environ.get("FIOS_ACTIVE_MLX"),
            "pid": os.getpid(), "sampled_at": int(time.time()),
        })


def inference_release_config(config, artifact):
    """Select an optional profile configuration bound to the installed release."""
    if config is None or active_artifact(artifact) is None:
        return config
    overlay = config.with_name(f"{config.stem}.release-{artifact}{config.suffix}")
    try:
        overlay.lstat()
    except FileNotFoundError:
        return config
    from .enrollment import private_path

    # Fail closed on a malformed release overlay. Falling back here could
    # start a worker with the wrong runtime identity after activation.
    private_path(overlay)
    return overlay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True, choices=NODES)
    parser.add_argument("--directory", type=Path, default=OBSERVATIONS)
    parser.add_argument("--watch", action="store_true", help="Repeat every five seconds")
    parser.add_argument("--remote", help="Approved management IPv4 address")
    parser.add_argument("--server-name", help="Approved core certificate SAN")
    parser.add_argument("--port", type=int, default=8742)
    for name in ("ca", "cert", "key"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--test-loopback", action="store_true")
    parser.add_argument("--inference-config", type=Path)
    parser.add_argument("--resident-text", action="store_true")
    parser.add_argument("--pair-config", type=Path)
    parser.add_argument("--research-config", type=Path)
    parser.add_argument("--sandbox-config", type=Path)
    parser.add_argument("--art-config", type=Path)
    parser.add_argument("--training-config", type=Path)
    parser.add_argument("--narrator-config", type=Path)
    parser.add_argument("--specialist-art-config", type=Path)
    parser.add_argument("--inference-socket", type=Path)
    parser.add_argument("--runtime-state", type=Path)
    parser.add_argument("--recover-orbstack", action="store_true")
    parser.add_argument("--supervisor-state", type=Path)
    parser.add_argument("--management-compose", type=Path)
    parser.add_argument("--management-port", type=int, default=8745)
    parser.add_argument("--management-release", type=Path)
    parser.add_argument("--preview-compose", type=Path)
    parser.add_argument("--search-compose", type=Path)
    parser.add_argument("--search-ledger", type=Path)
    parser.add_argument("--search-port", type=int, default=8748)
    parser.add_argument("--research-compose", type=Path)
    parser.add_argument("--research-port", type=int, default=8751)
    parser.add_argument("--retry-recovery", choices=("orbstack", "management-agent", "preview", "search", "research-reader"))
    parser.add_argument("--operation-requests", type=Path)
    parser.add_argument("--operation-receipts", type=Path)
    parser.add_argument("--operation-key", type=Path)
    parser.add_argument("--release-requests", type=Path)
    parser.add_argument("--release-receipts", type=Path)
    parser.add_argument("--operations-capacity", action="store_true")
    args = parser.parse_args()
    if (args.search_compose or args.research_compose) and (args.node != "fios-core" or not args.search_ledger):
        parser.error("The search supervisor requires a Mini Compose file and private ledger")
    if not all(1 <= port <= 65535 for port in (args.search_port, args.research_port)):
        parser.error("Use a valid loopback search port")
    if args.preview_compose and args.node != "fios-core":
        parser.error("The preview runs only on the Mini")
    if (args.management_compose or args.preview_compose or args.search_compose or args.research_compose or args.retry_recovery) and not args.supervisor_state:
        parser.error("Managed services require a private supervisor state directory")
    if (args.management_compose or args.preview_compose or args.search_compose or args.research_compose) and not args.recover_orbstack:
        parser.error("Managed containers require the native OrbStack supervisor")
    if args.management_release and not args.management_compose:
        parser.error("A management release requires the approved Compose configuration")
    if not 1 <= args.management_port <= 65535:
        parser.error("Use a valid loopback management port")
    if args.operation_requests or args.operation_receipts or args.operation_key:
        if (args.node == "fios-core" or not args.operation_requests or not args.operation_receipts
                or not args.operation_requests.is_dir() or not args.operation_receipts.is_dir()
                or args.operation_requests.resolve() == args.operation_receipts.resolve()
                or (args.remote and args.operation_key)
                or (not args.remote and not (args.operation_key and args.supervisor_state and args.recover_orbstack))):
            parser.error("Studio recovery relays require two separate installed directories and a supervisor-only key")
    if args.release_requests or args.release_receipts:
        if (not args.remote or not args.release_requests or not args.release_receipts
                or not args.release_requests.is_dir() or not args.release_receipts.is_dir()
                or args.release_requests.resolve() == args.release_receipts.resolve()):
            parser.error("The enrolled worker's release relay requires two installed directions")
    studio_runtime = any((args.pair_config, args.research_config, args.sandbox_config,
                          args.art_config, args.training_config, args.narrator_config, args.specialist_art_config))
    if args.remote and args.inference_config:
        args.inference_config = inference_release_config(args.inference_config, os.environ.get("FIOS_ACTIVE_ARTIFACT"))
    has_runtime = args.inference_config or studio_runtime
    if args.operations_capacity and (not args.remote or has_runtime):
        parser.error("Operations capacity reporting applies to an enrolled worker without inference")
    if args.recover_orbstack and (not args.watch or args.remote or has_runtime):
        parser.error("OrbStack recovery requires the native telemetry watch process")
    if studio_runtime and (not args.remote or args.node == "fios-core"):
        parser.error("Studio-only runtimes require an enrolled native Studio worker")
    try:
        if has_runtime:
            from agent.inference_worker import run_host

            def observe_runtime(node):
                report = observe(node)
                attest_readiness()
                return report

            run_host(args, observe_runtime)
            return
        if args.remote:
            from .worker import from_args
            from_args(args).run(observe)
            return
        recovery = supervisor = None
        key = None
        state = None
        if args.supervisor_state:
            if not args.recover_orbstack and not args.retry_recovery:
                parser.error("Supervisor state requires recovery or an explicit retry")
            from .orbstack_recovery import HostSupervisor, RecoveryBudget

            args.supervisor_state.mkdir(mode=0o700, exist_ok=True)
            boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                                           text=True, timeout=3).strip()
            budget = RecoveryBudget(args.supervisor_state / "recovery.sqlite", boot)
            if args.operation_key:
                from .operation_mailbox import load_key

                key = load_key(args.operation_key)
            if args.retry_recovery:
                budget.retry(args.retry_recovery)
                return
        else:
            budget = None
        if args.recover_orbstack:
            from .orbstack_recovery import OrbStackRecovery

            recovery = OrbStackRecovery(Path("/usr/local/bin/orb"), Path("/usr/local/bin/docker"), budget=budget)
            if budget:
                supervisor = HostSupervisor(recovery, budget, management=args.management_compose,
                                            preview=args.preview_compose, management_release=args.management_release,
                                            node=args.node, management_port=args.management_port,
                                            search=args.search_compose, search_ledger=args.search_ledger,
                                            search_port=args.search_port, research_reader=args.research_compose,
                                            research_port=args.research_port)
        while True:
            publish(args.directory, observe(args.node))
            if not args.watch:
                break
            if recovery:
                if supervisor:
                    if key:
                        from .operation_mailbox import service_retry

                        service_retry(args.node, args.operation_requests, args.operation_receipts, key, budget)
                    current = supervisor.check(suspended=(args.supervisor_state / "maintenance").is_file())
                    publish_document(args.directory, f"services-{args.node}.json",
                                     dict(version=1, node=args.node, sampled_at=int(time.time()), services=current))
                    if current.get("management-agent") == "ready":
                        attest_readiness()
                else:
                    current = recovery.check()
                if current != state:
                    print(f"OrbStack dependency {current}", flush=True)
                    state = current
            time.sleep(5)
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Observation failed: {error}\n")


if __name__ == "__main__":
    main()
