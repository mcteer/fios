"""Measure the ordinary, checked text-to-image path on a single isolated Studio."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Event, Thread
import time

from agent.art_runtime import ArtRuntime
from agent.art_workflow import ArtWithheld, checked_art
from agent.campaign_art import RESOLUTIONS, prepare_brief
from agent.macos_memory import footprint, headroom
from backend.project_art import HEADROOM


def swap_used():
    value = subprocess.check_output(['/usr/sbin/sysctl', '-n', 'vm.swapusage'], text=True, timeout=2)
    match = re.search(r'used = ([\d.]+)([KMG])', value)
    if match is None:
        raise ValueError('No swap observation')
    return int(float(match[1]) * {'K': 1024, 'M': 1024**2, 'G': 1024**3}[match[2]])


def run_case(runtime, preset, style, seed, memory):
    start = time.monotonic()
    before = swap_used()
    done = Event()
    observation = dict(peak_bytes=0, min_headroom=memory, swap_growth=0, samples=0,
                       min_disk_free=shutil.disk_usage(runtime.state).free)
    failures = []

    def observe():
        # Count the whole dedicated process group, including the native vision server.
        try:
            while not done.is_set():
                available, pressure = headroom(memory)
                observation['min_headroom'] = min(observation['min_headroom'], available)
                observation['swap_growth'] = max(observation['swap_growth'], swap_used() - before)
                space = shutil.disk_usage(runtime.state).free
                observation['min_disk_free'] = min(observation['min_disk_free'], space)
                if available < HEADROOM or pressure != 'normal' or observation['swap_growth'] or space < 1024**3:
                    raise ValueError('resource floor')
                with runtime.lock:
                    groups = {p.pid for p in runtime.processes}
                processes = subprocess.check_output(['/bin/ps','-axo','pid=,pgid='], text=True, timeout=2)
                total = 0
                for line in processes.splitlines():
                    pid, group = map(int, line.split())
                    if group in groups:
                        try:
                            total += footprint(pid)[0]
                        except ProcessLookupError:
                            pass  # A short-lived stage can exit during sampling.
                observation['peak_bytes'] = max(observation['peak_bytes'], total)
                observation['samples'] += 1
                done.wait(0.75)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            failures.append(type(error).__name__)
            runtime.stop()

    def current():
        if failures or time.monotonic() - start >= 300:
            raise RuntimeError('Missing capacity or exhausted deadline')

    stage_times = {}

    def timed(name, operation):
        def run(*args):
            begin = time.monotonic()
            try:
                return operation(*args)
            finally:
                stage_times[name] = round(time.monotonic() - begin, 3)
        return run

    runtime.arm()
    monitor = Thread(target=observe)
    monitor.start()
    try:
        png = checked_art(preset['brief'], preset['size'], seed, style=style, check_brief=timed("brief", runtime.check_brief),
                          normalize=timed("normalize", runtime.normalize), render=timed("render", runtime.render),
                          check_pixels=timed("pixels", runtime.check_pixels),
                          require_current=current)
        observation.update(state='ready', png_bytes=len(png), digest=sha256(png).hexdigest())
    except ArtWithheld as error:
        observation.update(state='withheld', stage=str(error))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        observation.update(state='failed', reason=type(error).__name__)
    finally:
        done.set()
        monitor.join()
        runtime.stop()
    observation.update(seconds=round(time.monotonic() - start, 2), stages=stage_times,
                       disposed=runtime.quiescent())
    if failures or observation['seconds'] >= 300 or not observation['samples'] or not observation['peak_bytes']:
        observation['state'] = 'failed'
    return observation


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('runtime', 'state', 'output'):
        cli.add_argument('--'+name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    runtime = ArtRuntime(args.runtime, args.state)
    memory = int(subprocess.check_output(['/usr/sbin/sysctl','-n','hw.memsize']))
    with args.output.open('x') as report:
        for tier, ratios in RESOLUTIONS.items():
            for i, (ratio, size) in enumerate(ratios.items()):
                style = ('fantasy', 'realistic')[i % 2]
                preset = prepare_brief('campaign', style, ratio, 'A blue ceramic jug on a linen cloth beside an open window.', [], resolution=tier)
                for repeat in range(4):
                    row = run_case(runtime, preset, style, 39147 + repeat, memory)
                    row.update(profile=runtime.revision, tier=tier, ratio=ratio, size=size, repeat=repeat)
                    report.write(json.dumps(row) + "\n")
                    report.flush()
                    print(tier, ratio, repeat, row['state'], row['seconds'], flush=True)
                    if row['state'] != 'ready' or not row['disposed']:
                        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
