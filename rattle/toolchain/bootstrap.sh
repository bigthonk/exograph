#!/bin/sh
# Starts the Rattle bootstrap in a detached container. The source is copied into the
# Docker volume `rattle-src`, so the checkout on the host is never written to.
#   Progress:  docker logs --tail 20 rattle-bootstrap
#   Result:    /src/rattle/build/rattle inside the volume
set -eu
CHECKOUT=${1:-/Users/dancarroll/Documents/github/rattle}
docker build --platform linux/amd64 -t rattle-builder "$(dirname "$0")"
docker volume create rattle-src >/dev/null
docker run --rm --platform linux/amd64 -v "$CHECKOUT":/host:ro -v rattle-src:/src rattle-builder \
  sh -c '[ -e /src/rattle/bootstrap.sh ] || (cd /host && tar cf - --exclude=.git . | tar xf - -C /src)'
docker run -d --name rattle-bootstrap --platform linux/amd64 -v rattle-src:/src rattle-builder \
  sh -c 'cd /src/antt && rustup target add x86_64-unknown-linux-musl && cd /src/rattle && date && ./bootstrap.sh; echo "exit=$?"; date'
