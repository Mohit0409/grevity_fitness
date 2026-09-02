#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

CONFIG="${GRAVITY_ENV_FILE:-$HOME/.config/gravity/gravity.env}"
REPO="$(cat "$HOME/.config/gravity/repository")"
PORT="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_PORT)"
PORT="${PORT:-8787}"
listeners="$(ss -ltnp 2>/dev/null || true)"
if printf '%s\n' "$listeners" | grep -E "(^|[[:space:]])127\.0\.0\.1:$PORT([[:space:]]|$)" >/dev/null; then
  if printf '%s\n' "$listeners" | grep -E "(0\.0\.0\.0|\[::\]|\*):$PORT([[:space:]]|$)" >/dev/null; then
    echo "Unsafe public listener detected on port $PORT." >&2
    exit 1
  fi
  inspection="socket-table"
else
  RUNTIME_DIR="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_RUNTIME_DIR)"
  if [ -z "$RUNTIME_DIR" ]; then
    RUNTIME_DIR="$REPO/.gravity"
  elif [[ "$RUNTIME_DIR" != /* ]]; then
    RUNTIME_DIR="$REPO/$RUNTIME_DIR"
  fi
  STATE_FILE="$RUNTIME_DIR/gravity.state.json"
  python3 - "$STATE_FILE" "$PORT" <<'PY'
import json
from pathlib import Path
import sys

state_path = Path(sys.argv[1])
expected_port = int(sys.argv[2])
try:
    state = json.loads(state_path.read_text(encoding="utf-8"))
except (OSError, ValueError, json.JSONDecodeError) as exc:
    raise SystemExit(f"Runtime listener state is unavailable: {exc}")
if state.get("host") != "127.0.0.1":
    raise SystemExit(f"Unsafe runtime host in {state_path}: {state.get('host')!r}")
if int(state.get("port", -1)) != expected_port:
    raise SystemExit(
        f"Runtime port mismatch in {state_path}: {state.get('port')!r} != {expected_port}"
    )
PY
  inspection="runtime-state"
fi
curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" | grep -Fq '"service":"Gravity Fitness"'
echo "networkBoundary=loopback-only port=$PORT inspection=$inspection"
ADMS_ENABLED="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_BIOMETRIC_ADMS_ENABLED)"
case "${ADMS_ENABLED,,}" in
  1|true|yes|on)
    ADMS_HOST="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_BIOMETRIC_ADMS_HOST)"
    ADMS_HOST="${ADMS_HOST:-127.0.0.1}"
    ADMS_PORT="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_BIOMETRIC_ADMS_PORT)"
    ADMS_PORT="${ADMS_PORT:-8088}"
    ADMS_ALLOWED="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_BIOMETRIC_ADMS_ALLOWED_IPS)"
    [ "$ADMS_HOST" = '127.0.0.1' ] || [ -n "$ADMS_ALLOWED" ] || { echo 'LAN F09 ADMS has no source-IP allowlist.' >&2; exit 1; }
    printf '%s
' "$listeners" | grep -E ":$ADMS_PORT([[:space:]]|$)" >/dev/null || { echo "F09 ADMS listener missing on port $ADMS_PORT." >&2; exit 1; }
    REAL_OUTBOUND="$(python3 "$REPO/scripts/gravity-env.py" --config "$CONFIG" --print GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED)"
    echo "biometricAdms=enabled host=$ADMS_HOST port=$ADMS_PORT realOutbound=${REAL_OUTBOUND:-false}"
    ;;
  *) echo 'biometricAdms=disabled realOutbound=false' ;;
esac
sv status gravity gravity-health || true
if [ -f "$HOME/.config/gravity/enable-tunnel" ]; then sv status gravity-tunnel || true; fi
