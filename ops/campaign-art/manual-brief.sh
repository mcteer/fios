#!/bin/sh
# Run from the repository on the Mini. Only the entered line reaches the Studio.
set -eu
host=mcteer@fios-edge-a.local
style=${1:-fantasy}
case "$style" in fantasy|realistic) ;; *) echo 'Choose fantasy or realistic.' >&2; exit 2;; esac
cd "$(dirname "$0")/../.."
work=$(ssh -n -o BatchMode=yes "$host" '/usr/bin/mktemp -d /private/tmp/fios-art-review.XXXXXXXX')
case "$work" in /private/tmp/fios-art-review.????????) ;; *) exit 2;; esac
case "${work##*.}" in *[!a-zA-Z0-9]*) exit 2;; esac
cleanup() { ssh -o BatchMode=yes "$host" "/bin/rm -rf '$work'" </dev/null; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
# Stage the fixed classifier and its data only. This path has no image generator.
COPYFILE_DISABLE=1 tar cf - src/agent/art_policy.py src/agent/art_workflow.py src/agent/art_vision.py \
  src/agent/campaign_art.py src/agent/image_profiles.toml src/agent/harness.py src/backend/art_png.py \
  src/agent/authoring.toml src/backend/project_modes.py src/backend/enrollment.py src/backend/job_ledger.py src/backend/inventory.py \
  tests/macos/qualify_campaign_art.py ops/campaign-art/flash-next-macos-arm64.lock \
  | ssh "$host" "cd '$work' && tar xf -"
ssh "$host" /bin/sh -s -- "$work" <<'SETUP'
set -eu
cd "$1"
pack="$HOME/Library/Application Support/fios/verified/2b879488493abdbcdc5f80ee549e643669cfa61ad842db7df79eecf3d6be1bcc/model"
test -d "$pack"
/opt/homebrew/bin/python3.15 -m venv env
env/bin/python -m pip --isolated install --quiet --disable-pip-version-check --no-cache-dir --require-hashes \
    --only-binary=:all: --no-deps -r ops/campaign-art/flash-next-macos-arm64.lock
SETUP
# Dependency setup ends before the operator enters a scene. Deny Internet
# connections for the checker itself and use only the permanent local model.
printf '%s\n' 'Enter one non-graphic scene and press Return. This checks the brief only.' >&2
ssh -T "$host" "cd '$work' && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src HF_HUB_OFFLINE=1 \
  /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network-outbound (remote ip))(deny network-inbound (local ip))' \
  env/bin/python -B tests/macos/qualify_campaign_art.py --manual --style '$style' \
  --vlm-model \"\$HOME/Library/Application Support/fios/verified/2b879488493abdbcdc5f80ee549e643669cfa61ad842db7df79eecf3d6be1bcc/model\""
