#!/bin/sh
# Run as the signed-in MLX-Serve user on a Studio. No sudo.
set -eu
umask 077
cd "$(dirname "$0")"
root="$HOME/Library/Application Support/Fios/mlx-watchdog"
label=dev.mcteer.fios.mlx-watchdog
plist="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
test "$(id -u)" != 0 && test "$(stat -f %Su /dev/console)" = "$(id -un)" || { echo 'Expected the signed-in desktop user' >&2; exit 1; }
test -x /Applications/MLX-Serve.app/Contents/MacOS/MLXCore
launchctl print "$domain" >/dev/null
/usr/bin/python3 -c 'import sys; assert sys.version_info >= (3, 8)'
plutil -lint "$label.plist"
mkdir -p "$root" "$HOME/Library/LaunchAgents"
# Record the pre-install preference once, including the absent/default case.
if [ ! -e "$root/original-start-setting" ]; then
  { defaults read com.dalcu.mlx-core startServerAtLaunch 2>/dev/null || echo unset; } > "$root/original-start-setting"
fi
if launchctl print "$domain/$label" >/dev/null 2>&1; then launchctl bootout "$domain/$label"; fi
install -m 600 watchdog.py "$root/watchdog.py"
install -m 600 "$label.plist" "$plist"
defaults write com.dalcu.mlx-core startServerAtLaunch -bool true
launchctl bootstrap "$domain" "$plist"
