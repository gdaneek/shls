#!/usr/bin/env bash
# Apply one project table now and before Docker starts on systemd hosts.
set -euo pipefail
cd "$(dirname "$0")"

unit=mini-checkers-firewall.service
service=/etc/systemd/system/$unit
rules=/etc/mini-checkers.nft
root=()
(( EUID == 0 )) || root=(sudo)

# Never overwrite or remove an unrelated local configuration.
check_files() {
  if [[ -L $service || -L $rules ]] ||
     { [[ -f $service ]] && ! grep -qx 'Description=Mini Checkers bridge firewall' "$service"; } ||
     { [[ -f $rules ]] && ! grep -qx 'table bridge mini_checkers' "$rules"; }; then
    echo "Refusing to change unrelated files. Inspect $service and $rules." >&2
    exit 1
  fi
}

case "${1:-}" in
  apply)
    if [[ -d /run/systemd/system ]]; then
      check_files
      "${root[@]}" nft --check -f mini-checkers.nft
      # Boot uses root-owned snapshots, independent of the checkout and working directory.
      "${root[@]}" install -o root -g root -m 0644 mini-checkers.nft "$rules"
      "${root[@]}" install -o root -g root -m 0644 "$unit" "$service"
      "${root[@]}" systemctl daemon-reload
      "${root[@]}" systemctl enable --now "$unit"
    else
      "${root[@]}" nft -f mini-checkers.nft
      echo 'No systemd. Reapply the rules after reboot.' >&2
    fi
    echo 'Firewall applied to bridge mini_checkers'
    ;;
  rollback)
    check_files
    if [[ -f $service ]]; then
      "${root[@]}" systemctl disable --now "$unit"
      "${root[@]}" rm -f -- "$service"
      "${root[@]}" systemctl daemon-reload
    fi
    # The rules may have been installed before an interrupted unit install.
    if [[ -f $rules ]]; then "${root[@]}" rm -f -- "$rules"; fi
    if "${root[@]}" nft list table bridge mini_checkers >/dev/null 2>&1; then
      "${root[@]}" nft delete table bridge mini_checkers
    fi
    echo 'Mini Checkers firewall removed'
    ;;
  status)
    "${root[@]}" nft list table bridge mini_checkers
    if [[ -d /run/systemd/system ]]; then
      systemctl is-enabled "$unit"
    fi
    ;;
  *)
    echo "usage: $0 apply|rollback|status" >&2
    exit 2
    ;;
esac
