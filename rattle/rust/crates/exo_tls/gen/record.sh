#!/bin/bash
# Records handshakes of exo_tls (fixed randomness and time, examples/record.rs) against
# OpenSSL's s_server (ECDSA leaf, RSA leaf, IP host, wrong host, and a server that asks
# for a client certificate), and writes src/tests/vectors.rs. Run from the crate directory, inside the rattle/rust/ cargo workspace:
#   bash gen/record.sh > src/tests/vectors.rs
# Needs python3 with cryptography, and openssl 3. Stops only the servers it started.
set -euo pipefail
dir=$(mktemp -d)
python3 gen/certs.py "$dir"
cargo build -q --example record
bin=$(cargo metadata --format-version 1 --no-deps | python3 -c 'import json,sys; print(json.load(sys.stdin)["target_directory"])')/debug/examples/record
now=1893456000 # 2030-01-01T00:00:00Z
# label, server certificate, host the client asks for
runs="ecdsa:ecdsa:tls.test rsa:rsa:tls.test ip:ecdsa:127.0.0.1 wrong_host:ecdsa:wrong.test cert_request:ecdsa:tls.test"
for run in $runs; do
  IFS=: read -r label cert host <<< "$run"
  port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
  extra=""
  # -verify 1 sends a CertificateRequest and goes on without a client certificate.
  if [ "$label" = cert_request ]; then extra="-verify 1"; fi
  # shellcheck disable=SC2086
  openssl s_server $extra -quiet -www -accept "127.0.0.1:$port" -tls1_3 \
    -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups X25519 -alpn http/1.1 \
    -cert "$dir/$cert.pem" -key "$dir/$cert.key" > "$dir/$label-server.log" 2>&1 &
  pid=$!
  for _ in $(seq 1 50); do (echo > /dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 0.1; done
  "$bin" "127.0.0.1:$port" "$host" "$dir/root.pem" "$now" > "$dir/$label.txt"
  kill "$pid"; wait "$pid" 2>/dev/null || true
done
python3 - "$dir" <<'PY'
import sys, os
from cryptography import x509
from cryptography.hazmat.primitives import serialization
d = sys.argv[1]
root = x509.load_pem_x509_certificate(open(os.path.join(d, 'root.pem'), 'rb').read())
print('//! Made by `gen/record.sh`: exo_tls against `openssl s_server` (OpenSSL %s), with the' % os.popen('openssl version').read().split()[1])
print('//! randomness of `tests::entropy` and the time `tests::NOW`. Hex.')
print()
print('/// The test root (P-256), which signs both leaves.')
print('pub const ROOT: &str = "%s";' % root.public_bytes(serialization.Encoding.DER).hex())
about = {'ecdsa': 'ECDSA P-256 leaf, host tls.test', 'rsa': 'RSA-2048 leaf, host tls.test',
         'ip': 'ECDSA P-256 leaf, host 127.0.0.1', 'wrong_host': 'ECDSA P-256 leaf, host wrong.test (refused)',
         'cert_request': 'ECDSA P-256 leaf, host tls.test, a CertificateRequest'}
for label in ('ecdsa', 'rsa', 'ip', 'wrong_host', 'cert_request'):
    lines = dict(l.split(' ', 1) if ' ' in l else (l, '') for l in open(os.path.join(d, label + '.txt')).read().splitlines())
    up = label.upper()
    if 'ERROR' in lines:
        print('/// The client refused it: %s' % lines['ERROR'])
    print('/// %s: what the client sent, what the server sent, and the response read.' % about[label])
    print('pub const %s_CLIENT: &str = "%s";' % (up, lines['CLIENT']))
    print('pub const %s_SERVER: &str = "%s";' % (up, lines['SERVER']))
    if 'ERROR' not in lines:
        print('pub const %s_RESPONSE: &str = "%s";' % (up, lines['RESPONSE']))
        print('pub const %s_ALPN: &str = "%s";' % (up, lines['ALPN']))
PY
rm -rf "$dir"
