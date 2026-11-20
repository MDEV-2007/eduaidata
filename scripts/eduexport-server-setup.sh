#!/bin/sh
# IlmIldizi production: create or rotate EduExport credentials WITHOUT printing them.
# Run on the IlmIldizi server as root, only with the owner's approval:
#
#   sh eduexport-server-setup.sh --allowed-ips <ip>[,<ip>]      # first key
#   sh eduexport-server-setup.sh --rotate                        # add a second key
#   sh eduexport-server-setup.sh --remove-key <key_id>           # drop an old key
#
# It edits the env file the web container reads (compose `env_file: backend/.env`, default
# /opt/ilmildizi/backend/.env; override with ENV_FILE=...). The file is replaced atomically,
# keeping its owner and mode, and a backup (mode 600) is written next to it only after every
# check passed. The new "key_id:secret" goes ONLY to /root/eduexport-handover.txt (mode 600)
# for a one-time, owner-approved transfer. The pseudonym secret is created once and never
# rotated (rotating it changes every learner pseudonym). It does not restart anything: apply
# by recreating the web container afterwards (see PRODUCTION_CONFIGURATION.md, Stage 1).
# Nothing secret is written to stdout.
set -eu
ENV_FILE="${ENV_FILE:-/opt/ilmildizi/backend/.env}"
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
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE (the web container's env_file)" >&2; exit 2; }
umask 077

python3 - "$ENV_FILE" "$HANDOVER" "$MODE" "$IPS" "$REMOVE" <<'PY'
import os, re, secrets, shutil, sys, tempfile, time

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


# 1. Validate everything before touching any file.
keys = [k for k in get("EDUEXPORT_KEYS").split(",") if ":" in k]
ip_list = [ip.strip() for ip in ips.split(",") if ip.strip()]
if not all(re.fullmatch(r"[0-9a-fA-F:.]+", ip) for ip in ip_list):
    sys.exit("--allowed-ips must be comma-separated IP addresses")
if mode == "create" and keys:
    sys.exit("EDUEXPORT_KEYS is already set; use --rotate to add a key")
new_pair = None
if mode == "remove":
    kept = [k for k in keys if k.split(":", 1)[0] != remove]
    if len(kept) == len(keys):
        sys.exit(f"key id {remove!r} not found")
    if not kept:
        sys.exit("refusing to remove the last key; disable the export by clearing it by hand")
    put("EDUEXPORT_KEYS", ",".join(kept))
else:
    key_id = "eduintel-" + secrets.token_hex(4)
    new_pair = f"{key_id}:{secrets.token_urlsafe(48)}"
    put("EDUEXPORT_KEYS", ",".join([*keys, new_pair]))
    if not get("EDUEXPORT_PSEUDONYM_SECRET"):
        put("EDUEXPORT_PSEUDONYM_SECRET", secrets.token_urlsafe(48))
    if ip_list:
        put("EDUEXPORT_ALLOWED_IPS", ",".join(ip_list))
    put("EDUEXPORT_IS_SYNTHETIC", "False")

# 2. Backup (plain copy, then mode 600; it holds secrets).
backup = env_file + ".bak-eduexport-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
shutil.copyfile(env_file, backup)
os.chmod(backup, 0o600)

# 3. Handover file, mode 600 even if an old one existed.
if new_pair:
    fd = os.open(handover, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new_pair + "\n")
    os.chmod(handover, 0o600)
    print(f"new key id: {new_pair.split(':', 1)[0]} (secret written to {handover}, mode 600)")

# 4. Atomic replace of the env file, keeping owner and mode.
st = os.stat(env_file)
fd, tmp = tempfile.mkstemp(prefix=".eduexport-", dir=os.path.dirname(os.path.abspath(env_file)))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, st.st_mode & 0o7777)
    if hasattr(os, "chown"):
        os.chown(tmp, st.st_uid, st.st_gid)
    os.replace(tmp, env_file)
except BaseException:
    if os.path.exists(tmp):
        os.unlink(tmp)
    raise
print("backup:", backup)
print("keys configured:", len([k for k in get("EDUEXPORT_KEYS").split(",") if ":" in k]))
print("pseudonym secret set:", bool(get("EDUEXPORT_PSEUDONYM_SECRET")))
print("allowed IPs set:", bool(get("EDUEXPORT_ALLOWED_IPS")))
PY
printf '%s\n' "Next: recreate web (Stage 1), then: curl -s -o /dev/null -w '%{http_code}\\n' https://ilmildizi.uz/api/eduexport/v1/manifest  (expect 401)"
