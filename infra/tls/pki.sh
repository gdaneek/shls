#!/usr/bin/env bash
set -euo pipefail
umask 077
export LC_ALL=C

die() { echo "$*" >&2; exit 1; }
case "${1:-}:$#" in
  init:1|rotate:1|crl:1) ;;
  revoke:2) [[ $2 =~ ^[[:xdigit:]]{1,40}$ ]] || die "Expected a hex certificate serial" ;;
  *) die "Usage: $0 init | rotate | revoke SERIAL | crl" ;;
esac

script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
config=$script_dir/openssl.cnf
TLS_DIR=${TLS_DIR:-$script_dir/../../.local/tls}
if [[ $1 == init ]]; then mkdir -p -- "$TLS_DIR"; fi
[[ -d $TLS_DIR && ! -L $TLS_DIR && -O $TLS_DIR ]] || die "Expected an operator-owned TLS directory; run init first"
export TLS_DIR
TLS_DIR=$(cd -- "$TLS_DIR" && pwd -P)
[[ $(stat -c %a "$TLS_DIR") == 700 ]] || die "TLS_DIR must have mode 0700"
cd -- "$TLS_DIR"
exec 9<.
flock --exclusive 9
work=$(mktemp -d .work.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT

make_ca() {
  mkdir "$work/private"
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$work/private/ca.key"
  openssl req -new -x509 -sha256 -days 3650 -config "$config" -extensions root_ca \
    -key "$work/private/ca.key" -subj '/CN=Mini Checkers Local CA' -out "$work/private/ca.crt"
  touch "$work/private/index.txt"
  openssl rand -hex 16 > "$work/private/serial"
  echo 01 > "$work/private/crlnumber"
  mv -T -- "$work/private" private
}

publish_crl() {
  openssl ca -batch -config "$config" -gencrl -out "$work/ca.crl"
  openssl crl -in "$work/ca.crl" -noout -verify -CAfile ca.crt
  chmod 0444 "$work/ca.crl"
  mv -fT -- "$work/ca.crl" ca.crl
}

serial_of() {
  openssl x509 -in "$1" -noout -serial | cut -d= -f2
}

issue_leaf() {
  local leaf=$work/leaf serial
  mkdir "$leaf"
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$leaf/server.key"
  openssl req -new -config "$config" -key "$leaf/server.key" -subj '/CN=localhost' -out "$work/server.csr"
  openssl ca -batch -config "$config" -extensions server_tls -notext -in "$work/server.csr" -out "$leaf/server.crt"
  openssl verify -CAfile ca.crt -purpose sslserver -verify_hostname localhost "$leaf/server.crt"
  serial=$(serial_of "$leaf/server.crt")
  cat "$leaf/server.crt" "$leaf/server.key" > "$leaf/server.pem"
  # UID 101 in nginx reads individual bind mounts. Host access requires the 0700 TLS_DIR.
  chmod 0444 "$leaf/server.crt" "$leaf/server.key" "$leaf/server.pem"
  mv -T -- "$leaf" "versions/$serial"
  ln -s -- "versions/$serial" "$work/runtime"
  mv -Tf -- "$work/runtime" runtime
  echo "Active certificate: $serial"
}

case $1 in
  init)
    mkdir -p certs versions
    if [[ ! -e private ]]; then make_ca; fi
    if [[ ! -e ca.crt ]]; then
      install -m 0444 private/ca.crt "$work/ca.crt"
      mv -T -- "$work/ca.crt" ca.crt
    fi
    if [[ ! -e ca.crl ]]; then publish_crl; fi
    if [[ ! -e runtime ]]; then issue_leaf; fi
    openssl verify -CAfile ca.crt -CRLfile ca.crl -crl_check -purpose sslserver runtime/server.crt
    echo "Active certificate: $(serial_of runtime/server.crt)"
    ;;
  rotate)
    [[ -f runtime/server.crt ]] || die "Run init first"
    previous=$(serial_of runtime/server.crt)
    issue_leaf
    echo "Previous certificate: $previous"
    ;;
  crl)
    publish_crl
    ;;
  revoke)
    serial=${2^^}
    cert=certs/$serial.pem
    [[ -f $cert ]] || die "Unknown certificate serial: $serial"
    if ! awk -F '\t' -v s="$serial" '$1 == "R" && ("x" $4) == ("x" s) {found=1} END {exit !found}' private/index.txt; then
      openssl ca -batch -config "$config" -revoke "$cert"
    fi
    publish_crl
    if error=$(openssl verify -CAfile ca.crt -CRLfile ca.crl -crl_check "$cert" 2>&1); then
      die "Certificate $serial is still accepted"
    fi
    [[ $error == *'error 23 at 0 depth lookup: certificate revoked'* ]] || die "$error"
    echo "$error"
    if [[ $(serial_of runtime/server.crt) != "$serial" ]]; then
      rm -f -- "versions/$serial/server.key" "versions/$serial/server.pem"
    fi
    ;;
esac
