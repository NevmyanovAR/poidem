#!/usr/bin/env bash
# Acceptance ONLY: run inside a disposable Linux container with --network none.
# No Docker daemon, secrets, application data or real remote ACKs are used here.
set -euo pipefail
work="$(mktemp -d /tmp/poidem-update-order.XXXXXX)"
mkdir -p "$work/deploy/releases" "$work/bin"
cp /source/production.sh "$work/deploy/production.sh"
cd "$work"
export PATH="$work/bin:$PATH"
cat > bin/python3 <<'PY'
#!/bin/sh
case "$*" in
  *COMPOSE_PROJECT_NAME*) echo poidem-synthetic-order;;
  *RELEASE_TAG*) echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa;;
esac
PY
cat > bin/git <<'GIT'
#!/bin/sh
if [ "$1" = rev-parse ]; then echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; fi
exit 0
GIT
cat > bin/docker <<'DOCKER'
#!/bin/bash
set -eu
case " $* " in
  *" config "*) exit 0;;
  *" build "*) echo build >> events; exit 0;;
  *" erasure-reference "*) echo reference >> events; echo '{}'; exit 0;;
  *" verify-erasure "*) echo gate >> events; exit 0;;
  *" stop "*) echo stop >> events; rm -f running; exit 0;;
  *" ps "*)
    if [[ " $* " == *" -aq "* ]]; then echo synthetic-container;
    elif [[ -f running ]]; then printf 'api\nbot\n'; fi; exit 0;;
  *" inspect "*) echo 'synthetic poidem-api:old synthetic-immutable-id'; exit 0;;
  *"pg_dump"*) echo dump >> events; [[ "${FAIL_DUMP:-0}" == 0 ]] || exit 1; echo synthetic-dump; exit 0;;
  *"pg_restore"*) cat >/dev/null; exit 0;;
  *"version_num"*) echo 0020; exit 0;;
  *" backup "*) echo media >> events; echo synthetic-media; exit 0;;
  *" run --rm -T migrate "*)
    echo migrate >> events; [[ "${FAIL_MIGRATE:-0}" == 0 ]] || exit 1; exit 0;;
  *" nginx "*) exit 0;;
  *" up "*) echo start >> events; touch running; exit 0;;
esac
echo 'Unexpected synthetic command' >&2
exit 1
DOCKER
chmod +x bin/*
touch running
bash deploy/production.sh update --confirm-local-bot-stopped > success.log
build=$(grep -n '^build$' events | cut -d: -f1)
dump=$(grep -n '^dump$' events | cut -d: -f1)
migrate=$(grep -n '^migrate$' events | head -1 | cut -d: -f1)
[[ "$build" -lt "$dump" && "$dump" -lt "$migrate" && -f running ]]
echo 'PASS actual production.sh build -> stop -> backup -> migrate -> gate -> start'
: > events
touch running
if FAIL_MIGRATE=1 bash deploy/production.sh update --confirm-local-bot-stopped > failure.log; then exit 1; fi
[[ ! -f running ]] && ! grep -q '^start$' events
echo 'PASS migration failure leaves writers stopped'
: > events
touch running
if FAIL_DUMP=1 bash deploy/production.sh update --confirm-local-bot-stopped > dump-failure.log; then exit 1; fi
[[ ! -f running ]] && ! grep -q '^migrate$' events
echo 'PASS backup failure prevents migration'
touch deploy/releases/restore-review-required
if bash deploy/production.sh resume --confirm-local-bot-stopped > gate.log 2>&1; then exit 1; fi
[[ ! -f running ]]
echo 'PASS restore review gate prevents restart'
