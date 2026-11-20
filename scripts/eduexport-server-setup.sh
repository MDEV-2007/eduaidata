#!/bin/sh
# IlmIldizi production: create or rotate EduExport credentials WITHOUT printing them.
# Run on the IlmIldizi server as root, only with the owner's approval:
#
#   sh eduexport-server-setup.sh --allowed-ips <ip>[,<ip>]      # first key
#   sh eduexport-server-setup.sh --rotate                        # add a second key
#   sh eduexport-server-setup.sh --remove-key <key_id>           # drop an old key
#
# It edits /opt/ilmildizi/.env (a backup is kept next to it, mode 600) and writes the new
# "key_id:secret" ONLY to /root/eduexport-handover.txt (mode 600) for a one-time, owner-
# approved transfer. The pseudonym secret is created once and never rotated (rotating it
# changes every learner pseudonym). It does not restart anything: apply with the usual
# backend deploy afterwards. Nothing secret is written to stdout.
set -eu
ENV_FILE="${ENV_FILE:-/opt/ilmildizi/.env}"
HANDOVER="${HANDOVER:-/root/eduexport-handover.txt}"
MODE="create"
IPS=""
REMOVE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --allowed-ips) IPS="$2"; shift 2 ;;
        --rotate) MODE="rotate"; shift ;;
        --remove-key) MODE="remove"; REMOVE="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE" >&2; exit 2; }
umask 077
cp -p "$ENV_FILE" "$ENV_FILE.bak-eduexport-$(date -u +%Y%m%dT%H%M%SZ)"

python3 - "$ENV_FILE" "$HANDOVER" "$MODE" "$IPS" "$REMOVE" <<'PY'
import os, re, secrets, sys

env_file, handover, mode, ips, remove = sys.argv[1:6]
lines = open(env_file, encoding="utf-8").read().splitlines()


def get(name):
    for line in lines:
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def put(name, value):
    for i, line in enumerate(lines):
        if line.startswith(name + "="):
            lines[i] = f"{name}={value}"
            return
    lines.append(f"{name}={value}")


keys = [k for k in get("EDUEXPORT_KEYS").split(",") if ":" in k]
if mode == "create" and keys:
    sys.exit("EDUEXPORT_KEYS is already set; use --rotate to add a key")
if mode == "remove":
    kept = [k for k in keys if k.split(":", 1)[0] != remove]
    if len(kept) == len(keys):
        sys.exit(f"key id {remove!r} not found")
    if not kept:
        sys.exit("refusing to remove the last key; disable the export by clearing it by hand")
    put("EDUEXPORT_KEYS", ",".join(kept))
else:
    key_id = "eduintel-" + secrets.token_hex(4)
    secret = secrets.token_urlsafe(48)
    put("EDUEXPORT_KEYS", ",".join([*keys, f"{key_id}:{secret}"]))
    if not get("EDUEXPORT_PSEUDONYM_SECRET"):
        put("EDUEXPORT_PSEUDONYM_SECRET", secrets.token_urlsafe(48))
    if ips:
        if not all(re.fullmatch(r"[0-9a-fA-F:.]+", ip.strip()) for ip in ips.split(",")):
            sys.exit("--allowed-ips must be comma-separated IP addresses")
        put("EDUEXPORT_ALLOWED_IPS", ",".join(ip.strip() for ip in ips.split(",")))
    put("EDUEXPORT_IS_SYNTHETIC", "False")
    fd = os.open(handover, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"{key_id}:{secret}\n")
    print(f"new key id: {key_id} (secret written to {handover}, mode 600)")
open(env_file, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("keys configured:", len([k for k in get("EDUEXPORT_KEYS").split(",") if ":" in k]))
print("pseudonym secret set:", bool(get("EDUEXPORT_PSEUDONYM_SECRET")))
print("allowed IPs set:", bool(get("EDUEXPORT_ALLOWED_IPS")))
PY
echo "Next: apply with the backend deploy, then: curl -s -o /dev/null -w '%{http_code}\\n' https://ilmildizi.uz/api/eduexport/v1/manifest  (expect 401)"
