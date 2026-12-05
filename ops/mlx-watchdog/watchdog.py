"""One local health check per launchd invocation. No credentials or model requests."""
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time

APP = '/Applications/MLX-Serve.app'
CORE = APP + '/Contents/MacOS/MLXCore'
SERVER = APP + '/Contents/MacOS/mlx-serve'
ROOT = Path.home() / 'Library/Application Support/Fios/mlx-watchdog'
PORT = 11234
THRESHOLD = 3
COOLDOWN = 600


def probe():
    conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=5)
    try:
        conn.request('GET', '/health')
        res = conn.getresponse()
        if res.status in (401, 403, 404):
            return 'probe-config-error'  # credentials/endpoint changed; restarting will not fix it
        return 'healthy' if res.status == 200 and json.loads(res.read(4096)).get('status') == 'ok' else 'failed'
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return 'failed'
    finally:
        conn.close()


def rescan_catalog():
    """Ask the local registry to discover downloads without reloading the app."""
    conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=10)
    try:
        conn.request('POST', '/v1/models/rescan', body=b'')
        res = conn.getresponse()
        if res.status != 200:
            return {'error': 'HTTP %d' % res.status}
        payload = json.loads(res.read(4096))
        added = payload.get('added') if isinstance(payload, dict) else None
        if type(added) is not int or added < 0:
            return {'error': 'unexpected rescan response'}
        return {'added': added}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return {'error': type(exc).__name__}
    finally:
        conn.close()


def decide(state, result, now):
    failures = min(state.get('failures', 0) + 1, THRESHOLD) if result == 'failed' else 0
    retry = state.get('retry_after', 0)
    recover = failures == THRESHOLD and now >= retry
    return dict(status=result, failures=failures, retry_after=now + COOLDOWN if recover else retry), recover


def processes():
    # Only executable paths (comm), never arguments that could contain credentials.
    output = subprocess.check_output(['/bin/ps', '-axww', '-o', 'uid=,pid=,ppid=,lstart=,comm='],
                                     env=dict(os.environ, LC_ALL='C'), text=True, timeout=10)
    rows = {}
    for line in output.splitlines():
        fields = line.split(None, 8)
        if len(fields) == 9 and fields[0] == str(os.getuid()) and fields[8] in (CORE, SERVER):
            rows[int(fields[1])] = (int(fields[2]), tuple(fields[3:8]), fields[8])
    return rows


def targets(rows, listeners):
    cores = {pid for pid, (_, _, exe) in rows.items() if exe == CORE}
    workers = {pid for pid, (parent, _, exe) in rows.items() if exe == SERVER and
               (parent in cores or (parent == 1 and pid in listeners))}
    if len(cores) > 1 or not listeners <= workers:
        raise RuntimeError('ambiguous MLXCore or unexpected port owner; no restart')
    return sorted(cores) + sorted(workers)


def port_open():
    try:
        with socket.create_connection(('127.0.0.1', PORT), timeout=2):
            return True
    except ConnectionRefusedError:
        return False


def recover():
    if probe() != 'failed':
        return 'probe changed before restart; skipped'
    # Refuse to signal unrelated listeners. ps start time + path also protect against PID reuse.
    proc = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-iTCP:' + str(PORT), '-sTCP:LISTEN', '-t'],
                          capture_output=True, text=True, timeout=10)
    if proc.returncode not in (0, 1):
        raise RuntimeError('listener lookup failed')
    listeners = {int(p) for p in proc.stdout.split()}
    if not listeners and port_open():
        raise RuntimeError('unidentified listener; no restart')
    rows = processes()
    selected = targets(rows, listeners)

    def still_matches(pid):
        row = processes().get(pid)
        return row is not None and row[1:] == rows[pid][1:]

    for sig, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, 3)):
        for pid in selected:
            if still_matches(pid):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + grace
        while any(still_matches(pid) for pid in selected) and time.monotonic() < deadline:
            time.sleep(0.5)
    if probe() == 'healthy':
        return 'already recovered'
    if any(still_matches(pid) for pid in selected) or port_open():
        raise RuntimeError('app or port still occupied; no duplicate launch')
    subprocess.run(['/usr/bin/open', '-g', '-a', APP], check=True, timeout=15)
    return 'app launch requested'


def save(path, state):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state) + '\n')
    tmp.replace(path)


def main():
    os.umask(0o077)
    if (ROOT / 'paused').exists():
        return
    path = ROOT / 'state.json'
    old = json.loads(path.read_text()) if path.exists() else {}
    now = int(time.time())
    state, restart = decide(old, probe(), now)
    state.update(checked_at=now, last_action=old.get('last_action'), last_rescan=old.get('last_rescan'))
    if state['status'] == 'healthy':
        state['last_rescan'] = dict(at=now, **rescan_catalog())
    save(path, state)  # persist cooldown before sending any signals
    if restart:
        try:
            state['last_action'] = {'at': now, 'result': recover()}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            state['last_action'] = {'at': now, 'error': str(exc)}
            save(path, state)
            raise
        save(path, state)


if __name__ == '__main__':
    main()
