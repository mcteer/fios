# MLX-Serve watchdog on the Fios Macs

`fios-core` (local host, loopback-only listener), `fios-edge-a` (192.168.4.11), and `fios-edge-b` (192.168.4.12) run the same per-user macOS LaunchAgent as `mcteer`. Its source of truth is [`ops/mlx-watchdog/`](../ops/mlx-watchdog/). It runs **on each Mac**, not in Compose or via SSH, and needs neither sudo, network credentials, nor the gateway to recover. The existing GUI app still owns its workers, model settings and LAN configuration.

| Setting | Installed value |
| --- | --- |
| Agent | `~/Library/LaunchAgents/dev.mcteer.fios.mlx-watchdog.plist`, `gui/<uid>` (Aqua) |
| Script and state | `~/Library/Application Support/Fios/mlx-watchdog/{watchdog.py,state.json}` |
| Probe | `GET http://127.0.0.1:11234/health`, 5-second socket timeout, expects HTTP 200 and JSON `status: ok` |
| Schedule | At login/load, then every 60 seconds; the job exits between probes |
| Model discovery | Every healthy tick sends `POST http://127.0.0.1:11234/v1/models/rescan` (10-second socket timeout). MLX-Serve discovers new local models in place; no model list to maintain, inference request, or process restart. |
| Recovery | After 3 consecutive failed checks, recheck, then relaunch `/Applications/MLX-Serve.app` in the background. Allow 10 minutes before another attempt (persisted before restart). |
| App preference | `com.dalcu.mlx-core startServerAtLaunch = true` (absent on all three Macs before install); no model or API settings changed |

On failure the watchdog identifies the user's **exact bundled executables**, allows the app and its workers 10 seconds to exit on TERM, and only then escalates surviving matching processes to KILL. It checks process identity again before signaling and will not launch a duplicate on an occupied port. An unexpected listener, ambiguous app ownership, or a 401/403/404 from the probe needs operator attention, not an unbounded restart loop. A recovery can interrupt active inference. A healthy instance, even under load, is not recycled just to refresh it.

## Inspect and maintain

Run on any of the three Macs as `mcteer` (SSH works in an existing desktop session):

```sh
root="$HOME/Library/Application Support/Fios/mlx-watchdog"
job="gui/$(id -u)/dev.mcteer.fios.mlx-watchdog"
launchctl print "$job"
/usr/bin/plutil -p "$root/state.json"
curl -fsS --max-time 5 http://127.0.0.1:11234/health
```

Look for a recent `checked_at` (Unix time), `status: healthy`, `failures: 0`, and launchd `last exit code = 0`. `state = not running` between ticks is normal. `last_action` records the last recovery or refusal. Stale timestamps mean the monitor itself is not checking; a cooldown expiry is not proof of recovery.

`last_rescan` in the same state file records the last attempt (`at` and either `added` or `error`). `added: 0` is normal when the catalog is up to date. A rescan error retries on the next healthy tick without contributing to the restart threshold. MLX-Serve decides which on-disk models are discoverable; the watchdog does not download weights, load them into memory, change peer sharing, or modify the LiteLLM allowlist.

For planned downtime, `touch "$root/paused"` **before** stopping the app (wait for any current check to exit). The pause survives logout. To resume, `rm "$root/paused"` and `launchctl kickstart "$job"`.

## Install or update

On `fios-core`, run from the Fios checkout in the signed-in desktop account:

```sh
/usr/bin/python3 -m unittest discover -s ops/mlx-watchdog && sh ops/mlx-watchdog/install.sh
```

For the edge Studios, install from the same checkout over SSH, one Studio at a time, with its desktop user signed in and its SSH host key already trusted. Both installation methods preserve the original autostart preference across updates and do not restart a healthy app.

```sh
host=mcteer@192.168.4.11  # then repeat for 192.168.4.12
stage=$(ssh -o StrictHostKeyChecking=yes "$host" 'mktemp -d /tmp/fios-watchdog.XXXXXXXX') &&
scp -o StrictHostKeyChecking=yes ops/mlx-watchdog/*.py ops/mlx-watchdog/*.plist ops/mlx-watchdog/install.sh "$host:$stage/" &&
ssh -o StrictHostKeyChecking=yes "$host" "cd '$stage' && /usr/bin/python3 -m unittest -q test_watchdog && sh install.sh && cd / && rm -r '$stage'"
```

To uninstall on any of the three Macs (does not quit MLX-Serve):

```sh
root="$HOME/Library/Application Support/Fios/mlx-watchdog"
label=dev.mcteer.fios.mlx-watchdog
launchctl bootout "gui/$(id -u)/$label"
rm "$HOME/Library/LaunchAgents/$label.plist"
case "$(cat "$root/original-start-setting")" in
  unset) defaults delete com.dalcu.mlx-core startServerAtLaunch ;;
  0) defaults write com.dalcu.mlx-core startServerAtLaunch -bool false ;;
  1) defaults write com.dalcu.mlx-core startServerAtLaunch -bool true ;;
esac
```

The private script, heartbeat and original setting may be kept for inspection after unload. For a fresh install after changing the preference manually, archive that directory first.

## Availability boundary

Verified at rollout: MLX-Serve 26.12.1, FileVault enabled, AC system sleep disabled and AC power-failure restart enabled on all three Macs. These settings were inspected, not changed. The agent cannot run while the host is off/asleep, at the FileVault unlock screen, or before `mcteer` signs into the GUI. It does not test model-specific inference or detect a LAN/gateway outage. A controlled cold-boot or live process-failure drill needs a maintenance window; coordinate one Studio at a time rather than stopping both for a test.
