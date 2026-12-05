# Video Studio prerequisite

The adapter's approved model is configurable with `FIOS_VIDEO_MODEL` (now defaulting to `ddalcu/FastH3-Omni-MLX-Serve-8bit`).

Both configured Studios previously advertised `dgrauet/ltx-2.3-mlx-q4`, but an approved generation currently returns HTTP 500 because the LTX text encoder is not configured:

```text
LTX's text encoder is not installed: a 2.3 pack reads mlx-community/gemma-3-12b-it-4bit (or LTX_GEMMA_DIR)
```

The Fios host cannot SSH into either Studio with the available identity (`Permission denied (publickey,password,keyboard-interactive)`). Run the following on **each Studio**, using the account that owns MLX-Serve:

```sh
find "$HOME/.mlx-serve/models" -maxdepth 4 -type d \( -iname '*gemma-3-12b*' -o -iname '*ltx*' \) -print
```

If the encoder directory exists, restart MLX-Serve with its supported environment pointing to that directory:

```sh
export LTX_GEMMA_DIR="$HOME/.mlx-serve/models/mlx-community/gemma-3-12b-it-4bit"
```

Keep that variable in the MLX-Serve launch configuration/environment so it survives restart. If the directory is absent, install the `mlx-community/gemma-3-12b-it-4bit` model through that Studio's MLX-Serve model manager first, then set the variable and restart the server. Do not download it on the 24 GB Fios mini.

After both Studios restart, validate from Fios with the reusable guard:

```sh
python3 scripts/check-video-model.py dgrauet/ltx-2.3-mlx-q4
```

The guard requires the exact model on both Studios, `video` capability, and no provider error. Use the same command with the exact FastH3 model ID once it appears in both catalogs.

The expected state is not `error`. Then rerun the authenticated short video smoke through `https://fios.mcteer.dev:9443/v1/video/generations`.
