#!/usr/bin/env bash
# Manual operator runbook for this single 0021 -> 0021 release. See RELEASE_D84.md.
set -euo pipefail
umask 077
cd /srv/poidem
new=${1:?pass the published commit SHA}
phase=${2:?check, backup, update, verify, timer or rollback}
old=bf7bde996833add22ad2d42d885f822024ed77f0
tag=release-d84-perf-0021-20261212
trap 'echo "STOP at line $LINENO. Check services and timer state before continuing." >&2' ERR
[[ $new =~ ^[0-9a-f]{40}$ && $(git rev-parse "$tag^{commit}") == "$new" ]]
git merge-base --is-ancestor "$old" "$new"
git merge-base --is-ancestor "$new" origin/backend-dev
git diff --quiet "$old" "$new" -- backend/migrations backend/src/poidem/db compose.production.yaml deploy/production.sh deploy/configure.py
changes=$(git status --porcelain --untracked-files=normal)
[[ -z $changes ]]
[[ -z ${POIDEM_PRODUCTION_ENV-} && -z ${POIDEM_COMPOSE_PROJECT-} && -z ${RELEASE_TAG-} ]]
[[ -z ${DOCKER_HOST-} && -z ${DOCKER_CONTEXT-} && $(docker context show) == default ]]
[[ ! -e deploy/releases/restore-review-required && ! -e deploy/releases/backup-resume-required ]]
[[ -f deploy/production.env && ! -L deploy/production.env ]]
base="$PWD/deploy/releases/d84-$new"
exec 8>deploy/releases/d84.lock
flock -n 8
project=$(python3 deploy/configure.py public-value COMPOSE_PROJECT_NAME)
[[ $(python3 deploy/configure.py public-value APP_DOMAIN) == gopoidem.ru ]]
dc() { docker compose --project-name "$project" --env-file deploy/production.env -f compose.production.yaml "$@"; }
schema() {
  local revision
  revision=$(dc exec -T db sh -c 'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT version_num FROM alembic_version"')
  echo "Schema: $revision"
  [[ $revision == 0021 ]]
}
image_id() { docker image inspect --format '{{.Id}}' "$1"; }
live() {
  local head rt service id image
  head=$(git rev-parse HEAD)
  rt=$(python3 deploy/configure.py public-value RELEASE_TAG)
  printf 'Checkout %s, RELEASE_TAG %s\n' "$head" "$rt"
  [[ $head == "$1" && $rt =~ ^[0-9a-f]{12,40}$ && $head == "$rt"* ]]
  bash deploy/production.sh check
  schema
  for service in db api bot web; do
    id=$(dc ps -q "$service")
    [[ -n $id && $id != *$'\n'* ]]
    docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}} {{.State.Health.Status}}' "$id"
    [[ $(docker inspect --format '{{.State.Health.Status}}' "$id") == healthy ]]
    if [[ $service != db ]]; then
      image=poidem-api:$rt
      if [[ $service == web ]]; then image=poidem-web:$rt; fi
      [[ $(docker inspect --format '{{.Config.Image}}' "$id") == "$image" ]]
      [[ $(docker inspect --format '{{.Image}}' "$id") == "$(image_id "$image")" ]]
    fi
  done
  local bots
  bots=$(docker ps --filter label=com.docker.compose.service=bot -q --no-trunc)
  [[ -n $bots && $bots == "$(docker inspect --format '{{.Id}}' "$(dc ps -q bot)")" ]]
  dc exec -T bot python /opt/ops/media.py bot-health
  dc exec -T api python -m poidem.photo_verification_config
  dc exec -T api python -c 'from poidem.settings import load_settings
s = load_settings()
if (s.photo_verification_pending_hours, s.photo_verification_reviewed_retention_hours, s.photo_max_bytes) != (72, 0, 10485760): raise SystemExit("Unexpected photo policy or upload limit")'
  [[ $(dc run --rm --no-deps -T ops schema-head) == 0021 ]]
  dc run --rm --no-deps -T ops verify-erasure --confirm-journal-current >/dev/null
  curl -fsS --max-time 15 https://gopoidem.ru/health | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "ok")'
  echo 'OK: db/api/web/bot healthy, one Compose bot, HTTPS, journal, 0021, photo 72/0 and 10 MiB'
}
quiet_backup() {
  [[ $(systemctl show poidem-backup.timer -p ActiveState --value) == inactive ]]
  [[ $(systemctl show poidem-backup.service -p ActiveState --value) == inactive ]]
}
same_env() {
  python3 - "$base/production.env" "$1" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "deploy")
from configure import read_env
a, b = [read_env(Path(p)) for p in sys.argv[1:]]
a.pop("RELEASE_TAG")
b.pop("RELEASE_TAG")
if a != b:
    raise SystemExit("Other configuration changed. STOP.")
PY
}
receipt() {
  python3 - "$base/full.json" "$1" <<'PY'
import json, sys
from pathlib import Path
a, b = [json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in sys.argv[1:]]
if a["format"] != "poidem-full-v1" or any(a[k] != b[k] for k in ("name", "format", "size", "sha256", "created_at")):
    raise SystemExit("Expected the fresh full backup receipt. STOP.")
print("Matching encrypted bundle:", a["name"], a["size"], a["sha256"], "downtime (s):", a["downtime_seconds"])
PY
}
case "$phase" in
  check)
    [[ $(git branch --show-current) == backend-dev ]]
    live "$old"
    command -v age >/dev/null
    python3 -c 'import sys; sys.path.insert(0,"deploy"); from configure import read_env; from pathlib import Path; sys.exit(read_env(Path("deploy/backup.env")).get("BACKUP_DESTINATION") != "local")'
    python3 deploy/scheduled_backup.py --env-file deploy/backup.env --measure
    df -h /srv/poidem
    ;;
  backup)
    [[ $(git branch --show-current) == backend-dev ]]
    live "$old"
    mkdir -m 700 "$base"
    git rev-parse HEAD > "$base/sha"
    python3 deploy/configure.py public-value RELEASE_TAG > "$base/release-tag"
    install -m 600 deploy/production.env "$base/production.env"
    install -m 600 deploy/backup.env "$base/backup.env"
    for service in api bot web db; do
      docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}}' "$(dc ps -q "$service")"
    done > "$base/images.txt"
    for image in poidem-api poidem-web; do
      id=$(image_id "$image:$(cat "$base/release-tag")")
      echo "$id" > "$base/$image.id"
      docker image tag "$id" "$image:before-d84-$new"
    done
    systemctl show poidem-backup.timer -p ActiveState --value > "$base/timer"
    if [[ $(cat "$base/timer") == active ]]; then sudo -n systemctl stop poidem-backup.timer; fi
    quiet_backup
    python3 deploy/scheduled_backup.py --env-file deploy/backup.env --trial > "$base/full.json"
    python3 deploy/backup_download.py describe > "$base/descriptor.json"
    receipt "$base/descriptor.json"
    live "$old"
    echo 'Next: verify the encrypted kit on Windows.'
    ;;
  update)
    [[ $(git branch --show-current) == backend-dev && $(cat "$base/sha") == "$old" ]]
    quiet_backup
    receipt "$base/descriptor.json"
    receipt "$base/offhost.json"
    cmp -s deploy/production.env "$base/production.env"
    cmp -s deploy/backup.env "$base/backup.env"
    live "$old"
    (umask 022; git merge --ff-only "$new")
    [[ $(git rev-parse HEAD) == "$new" ]]
    # Validate the standard set-release result privately before the atomic switch.
    install -m 600 deploy/production.env "$base/candidate.env"
    POIDEM_PRODUCTION_ENV="$base/candidate.env" python3 deploy/configure.py set-release "$new"
    same_env "$base/candidate.env"
    cmp -s deploy/production.env "$base/production.env"
    mv -T "$base/candidate.env" deploy/production.env
    bash deploy/production.sh check
    # update builds BOTH images before its first ops invocation.
    bash deploy/production.sh update --confirm-local-bot-stopped 2>&1 | tee "$base/update.log"
    same_env deploy/production.env
    live "$new"
    ;;
  verify)
    same_env deploy/production.env
    live "$new"
    ;;
  timer)
    current=$(git rev-parse HEAD)
    [[ $current == "$old" || $current == "$new" ]]
    same_env deploy/production.env
    live "$current"
    case "$(cat "$base/timer")" in
      active) sudo -n systemctl start poidem-backup.timer
              systemctl is-active --quiet poidem-backup.timer
              systemctl list-timers --all poidem-backup.timer ;;
      inactive) echo 'Timer previously inactive. Left unchanged.' ;;
      *) echo 'Unknown timer baseline. STOP.' >&2; exit 1 ;;
    esac
    ;;
  rollback)
    [[ $(git rev-parse HEAD) == "$new" && $(cat "$base/sha") == "$old" ]]
    same_env deploy/production.env
    schema
    rt=$(cat "$base/release-tag")
    [[ $rt =~ ^[0-9a-f]{12,40}$ && $old == "$rt"* ]]
    for image in poidem-api poidem-web; do
      [[ $(image_id "$image:$rt") == "$(cat "$base/$image.id")" ]]
    done
    migrations=$(dc --profile tools ps --status running -q migrate)
    [[ -z $migrations ]]
    if systemctl is-active --quiet poidem-backup.timer; then sudo -n systemctl stop poidem-backup.timer; fi
    quiet_backup
    dc stop -t 40 bot api web
    (umask 022; git switch --detach "$old")
    install -m 600 "$base/production.env" "$base/restore.env"
    mv -T "$base/restore.env" deploy/production.env
    bash deploy/production.sh resume --confirm-local-bot-stopped
    live "$old"
    echo 'Old images and same 0021 volumes. HEAD detached. Verify, then run timer.'
    ;;
  *) exit 2 ;;
esac
