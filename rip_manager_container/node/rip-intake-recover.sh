#!/bin/bash
# Root-owned optional helper. No API or sudo escalation; only exact configured mount.
set -eu
mountpoint=${RIP_NODE_MOUNTPOINT:?configure root-owned mountpoint}
expected=${RIP_NODE_EXPECTED_CIFS:?configure exact CIFS source}
lock=${RIP_NODE_RECOVERY_LOCK:?configure root-owned lock}
case "$mountpoint:$lock" in /*:/*) ;; *) exit 1;; esac
unit=$(systemd-escape --path --suffix=mount "$mountpoint")
exec 9<"$lock"
flock -n -x 9 || exit 0
# Legacy/other node processes might not hold our lock. Never disturb them.
if pgrep -x makemkvcon >/dev/null || pgrep -x abcde >/dev/null || pgrep -x cdparanoia >/dev/null; then
    exit 0
fi
probe() {
    findmnt -rn -M "$mountpoint" -o SOURCE,FSTYPE | grep -Fx "$expected cifs" >/dev/null &&
    timeout 15 stat -f -- "$mountpoint" >/dev/null &&
    timeout 15 stat -- "$mountpoint" >/dev/null
}
probe && exit 0
# Do not touch a mount of another source. Restart normally; no force/lazy unmount.
current=$(findmnt -rn -M "$mountpoint" -o SOURCE,FSTYPE | grep -v ' autofs$' || true)
if [ -n "$current" ] && [ "$current" != "$expected cifs" ]; then
    echo "Unexpected mount at rip intake, leaving untouched" >&2
    exit 1
fi
systemctl restart "$unit"
probe
