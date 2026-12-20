#!/usr/bin/env bash
# Publish a verified local archive on an already mounted filesystem.
set -euo pipefail
umask 077
archive="$(realpath -e -- "$1")"
mount=$2
[[ "$mount" == /* && "$mount" != / && -f "$archive" ]] || exit 1

# Pin the directory first. An unmount cannot redirect subsequent writes to the host.
cd -P -- "$mount"
mountpoint -q . || { echo 'Backup target is not mounted' >&2; exit 1; }
device="$(stat -c %d .)"
[[ "$device" != "$(stat -c %d "$archive")" ]] || {
  echo 'Backup target must use a different filesystem' >&2; exit 1
}

directory=mini-checkers-backups
if [[ ! -e "$directory" ]]; then mkdir -m 700 "$directory"; fi
[[ ! -L "$directory" ]] || exit 1
cd -P -- "$directory"
[[ -O . && "$(stat -c %d:%a .)" == "$device:700" ]] || {
  echo 'Backup directory must be private and owned by the backup user' >&2; exit 1
}

partial="$(mktemp .copy-XXXXXX.partial)"
trap 'rm -f -- "$partial"' EXIT
cp -- "$archive" "$partial"
cmp -- "$archive" "$partial"
# A concurrent copy or an unrelated file with the same name must stay intact.
mv -nT -- "$partial" "${archive##*/}"
[[ ! -e "$partial" ]]
