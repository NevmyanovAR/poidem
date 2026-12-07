# Ручной выпуск D80–D82 и UX модерации на Tihost

Только **31.76.103.130 / deploy / /srv/poidem / https://gopoidem.ru**.
Релиз закрепляется тегом `release-moderation-0021-20261207` в `backend-dev`.
Тег разрешается в полный SHA; этот SHA используется как RELEASE_TAG. Hotfix
`1b2855faebd0a60daf69e3f08294221cf97f6fda` входит в историю. Ниже не first-start.
Ни одна серверная команда разработчиком не выполнялась. Не печатать env/полный
inspect, не копировать локальный .env, не обходить gates, не запускать второй бот.

Условия остановки: неясный checkout/образ/схема; изменения на сервере; нет
проверенного внешнего комплекта; ошибка B2/backup/migrate/health. При ошибке
не продолжать следующий блок. Фотоверификацию включать только после раздела 5.

## 1. А — PowerShell на компьютере

Убедиться, что нет локального polling с **production-токеном**. Отдельный
тестовый бот — другой бот; процессы не завершать по одному имени python.
Ключ уже должен быть доверенным в known_hosts; при новом fingerprint — проверить
его отдельно, не использовать StrictHostKeyChecking=no. Age identity уже должен
существовать у оператора вне VPS; при его отсутствии выпуск остановить.

```powershell
Set-Location C:\Users\arthur\Desktop\poidem
git fetch origin tag release-moderation-0021-20261207
if ($LASTEXITCODE -ne 0) { throw 'Тег не получен' }
$ReleaseSha = (git rev-parse 'release-moderation-0021-20261207^{commit}').Trim()
git show --no-patch --format=fuller $ReleaseSha
ssh-add "$env:USERPROFILE\.ssh\poidem_deploy"
ssh -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -i "$env:USERPROFILE\.ssh\poidem_deploy" deploy@31.76.103.130
```

Ожидание: показан SHA из отчёта релиза, открыта сессия **нового** сервера.
Без подтверждённой остановки локального production-polling флаг
`--confirm-local-bot-stopped` использовать нельзя.

## 2. Б — SSH-терминал: исходный релиз и внешняя копия ДО обновления

```bash
set -euo pipefail
umask 077
cd /srv/poidem
test "$(git branch --show-current)" = backend-dev
test -z "$(git status --porcelain --untracked-files=normal)"
OLD_SHA=$(git rev-parse HEAD)
printf 'Actual checkout: %s\n' "$OLD_SHA"
test "$OLD_SHA" = 1b2855faebd0a60daf69e3f08294221cf97f6fda
OLD_TAG=$(python3 deploy/configure.py public-value RELEASE_TAG)
PROJECT=$(python3 deploy/configure.py public-value COMPOSE_PROJECT_NAME)
DC=(docker compose --project-name "$PROJECT" --env-file deploy/production.env -f compose.production.yaml)
dc() { "${DC[@]}" "$@"; }
BASELINE="$PWD/deploy/releases/before-d80-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$BASELINE"
printf '%s\n' "$BASELINE" > deploy/releases/d80-baseline.path
printf '%s\n' "$OLD_SHA" > "$BASELINE/sha"
printf '%s\n' "$OLD_TAG" > "$BASELINE/release-tag"
install -m 600 deploy/production.env "$BASELINE/production.env"
for service in api bot web; do
  id=$(dc ps -q "$service"); test -n "$id"
  docker inspect --format '{{.Name}} {{.Config.Image}} {{.Image}} {{.State.Health.Status}}' "$id"
done | tee "$BASELINE/images.txt"
dc exec -T db sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT version_num FROM alembic_version"' | tee "$BASELINE/schema"
test "$(cat "$BASELINE/schema")" = 0020
bash deploy/production.sh check
dc run --rm --no-deps -T ops verify-erasure --confirm-journal-current
```

Ожидание: **фактически** 1b2855f, schema0020, три healthy-контейнера, api/bot —
`poidem-api:$OLD_TAG`, web — `poidem-web:$OLD_TAG`. Сохранены immutable image IDs.
Если SHA/теги/схема другие — **STOP**, сверить реальный релиз; не возвращать 19fb0f3.
Не удалять старые образы. При ошибке журнала не менять Fernet/journal_id/genesis.

При активном timer временно приостановить только расписание; не запускать новую
копию поверх уже работающего задания. Если unit не установлен, его не создавать:

```bash
if systemctl is-active --quiet poidem-backup.service; then echo 'Backup busy — STOP'; exit 1; fi
if systemctl is-active --quiet poidem-backup.timer; then
  printf 'active\n' > "$BASELINE/timer-was-active"
  sudo systemctl stop poidem-backup.timer
fi
test -f deploy/backup.env
test "$(python3 -c 'import sys; sys.path.insert(0,"deploy"); from configure import read_env; print(read_env(__import__("pathlib").Path("deploy/backup.env")).get("BACKUP_DESTINATION",""))')" = local
command -v age >/dev/null
python3 deploy/scheduled_backup.py --env-file deploy/backup.env --measure > "$BASELINE/size.json"
python3 -m json.tool "$BASELINE/size.json"
python3 deploy/scheduled_backup.py --env-file deploy/backup.env --trial > "$BASELINE/full-backup.json"
python3 deploy/backup_download.py describe > "$BASELINE/download-descriptor.json"
python3 -m json.tool "$BASELINE/download-descriptor.json"
dc ps
```

Ожидание: завершённый **poidem-full-v1** age-комплект с размером/SHA256, приложение
возобновлено; в full-backup.json — downtime_seconds. Здесь --trial — ручная копия
без новой политики ротации/включения timer, а не тестовые пользовательские данные.
При нехватке места/ключа/неполной копии — STOP. Шаблон backup.env поверх имеющегося
не копировать. Если local backup ещё не настроен — сначала существующий
[регламент](LOCAL_BACKUP_WINDOWS.md), с offline age identity и только public recipient на VPS.

## 3. А — второе окно PowerShell: скачать и проверить комплект

```powershell
Set-Location C:\Users\arthur\Desktop\poidem
$BackupDestination = Join-Path $env:USERPROFILE 'PoidemBackups\before-D80-0021'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\download-poidem-backup.ps1 -Server deploy@31.76.103.130 -IdentityFile "$env:USERPROFILE\.ssh\poidem_deploy" -RemoteDirectory /srv/poidem -Destination $BackupDestination
if ($LASTEXITCODE -ne 0) { throw 'Нет проверенной внешней копии' }
$Receipt = Get-ChildItem -LiteralPath $BackupDestination -Filter download-receipt.json -Recurse | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
if (!$Receipt) { throw 'Нет квитанции' }
$Meta = Get-Content -LiteralPath $Receipt.FullName -Raw | ConvertFrom-Json
$Encrypted = Join-Path $Receipt.DirectoryName $Meta.name
if ((Get-FileHash -LiteralPath $Encrypted -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Meta.sha256) { throw 'SHA256 не совпал' }
$RecoveryRoot = Join-Path $env:USERPROFILE ('PoidemRecovery\before-D80-' + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $RecoveryRoot | Out-Null
icacls.exe $RecoveryRoot /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Не удалось закрыть доступ к папке восстановления' }
$AgeIdentity = Read-Host 'Путь к имеющемуся offline age identity (не его содержимое)'
age.exe -d -i $AgeIdentity -o (Join-Path $RecoveryRoot 'kit.tar') $Encrypted
if ($LASTEXITCODE -ne 0) { throw 'Расшифровка не прошла' }
.\backend\.venv\Scripts\python.exe deploy/restore_bundle.py --archive (Join-Path $RecoveryRoot 'kit.tar') --destination (Join-Path $RecoveryRoot 'checked')
if ($LASTEXITCODE -ne 0) { throw 'Manifest/полнота комплекта не прошли' }
scp -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -i "$env:USERPROFILE\.ssh\poidem_deploy" $Receipt.FullName deploy@31.76.103.130:/srv/poidem/deploy/releases/d80-offhost-receipt.json
if ($LASTEXITCODE -ne 0) { throw 'Квитанция не передана' }
```

Ожидание: размер/SHA подтверждены скачивателем, bundle manifest и полный состав
прошли проверку. В checked должны быть snapshot/revision0020, database.dump,
media.tar и recovery с конфигурацией/ключами/journal.tar. Сверить revision/checkout
с разделом 2. Не передавать age identity на VPS. Не пересылать расшифрованные файлы
в чат/Git. Эта проверка manifest не является реальным восстановлением рабочей БД;
0020→0021/dump/restore/media уже проверены на синтетической копии в D83.

## 4. Б — продолжение SSH: получить закреплённый релиз, штатный update

```bash
cd /srv/poidem
BASELINE=$(cat deploy/releases/d80-baseline.path)
python3 - "$BASELINE/download-descriptor.json" deploy/releases/d80-offhost-receipt.json <<'PY'
import json, sys
a,b=[json.load(open(p)) for p in sys.argv[1:]]
assert all(a[k]==b[k] for k in ('name','size','sha256','format')), 'Off-host receipt mismatch — STOP'
print('Downloaded encrypted kit matches this baseline; NOT a journal ACK')
PY
test -z "$(git status --porcelain --untracked-files=normal)"
git fetch origin backend-dev tag release-moderation-0021-20261207
NEW_SHA=$(git rev-parse 'release-moderation-0021-20261207^{commit}')
git merge-base --is-ancestor HEAD "$NEW_SHA"
(umask 022; git merge --ff-only "$NEW_SHA")
test "$(git rev-parse HEAD)" = "$NEW_SHA"
python3 deploy/configure.py set-release "$NEW_SHA"
bash deploy/production.sh check
dc run --rm --no-deps -T ops verify-erasure --confirm-journal-current
bash deploy/production.sh update --confirm-local-bot-stopped 2>&1 | tee "$BASELINE/update.log"
dc exec -T db sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT version_num FROM alembic_version"'
dc run --rm --no-deps -T ops schema-head
dc run --rm -T migrate python -m alembic -c backend/alembic.ini check
curl --fail --silent --show-error https://gopoidem.ru/health
dc ps
test "$(dc ps --status running --services | grep -cx bot)" -eq 1
dc exec -T bot python /opt/ops/media.py bot-health
dc exec -T api python -c 'from poidem.settings import load_settings; assert load_settings().photo_max_bytes == 10485760; print("Profile photo limit: 10 MiB")'
```

Ожидание: checkout/RELEASE_TAG — полный NEW_SHA; schema/head **0021**, Alembic без
разницы моделей, HTTPS health200, db/api/web/bot healthy, один bot, два heartbeat
живы. UPDATE = build → backup старой0020 новым совместимым кодом → migrate →
verify → api/web → один bot. Совместимость проверена D83. Внутренний backup не
останавливается для скачивания и не заменяет внешний комплект разделов 2–3.
Ошибка на любом шаге — STOP: не выполнять downgrade/first-start/повторный init.
Git checkout выполняется со scoped umask022: новые публичные исходники должны
читаться UID10001 внутри образа, а не попадать в COPY с mode0600. Закрытые
env/backup остаются0600/0700; chmod -R для всего проекта не применять.
Логи при необходимости: `dc logs --tail 60 api bot`; не публиковать их без просмотра.

## 5. Б — production-фотоверификация: отдельное фактическое согласование

Пользователь **продуктово согласовал включение и72/0**: до72ч ожидания, после
решения сразу закрыть доступ и поставить снимки на удаление. Это отдельное
подтверждение production-условий, а не перенос тестового manual-local-согласия.
ФИО/организацию не добавлять. Полный текст перед камерой —
[photo-policy.example.json](../deploy/photo-policy.example.json), версия
`photo-verification-gopoidem-v1`. Юридическая проверка текста не заявляется.

**Остался один необходимый параметр:** существующий контакт поддержки. В коде
и документах он не найден. @ShallWeGoo_bot не пересылает свободные обращения,
поэтому не подставляется как поддержка. До указания настоящего контакта helper
отклонит placeholders: включение остановить, реквизиты/контакт не выдумывать.
В JSON approved=true фиксирует полученное продуктовое согласование, не правовую
экспертизу и не готовность незаполненного контакта.

После подстановки существующего контакта (в поле и в полном тексте) оператор выполняет:

```bash
cd /srv/poidem
test ! -e deploy/photo-policy.approved.json
install -m 600 deploy/photo-policy.example.json deploy/photo-policy.approved.json
nano deploy/photo-policy.approved.json
# Указать настоящий support_contact и тот же контакт в consent_text;72/0 уже согласованы.
python3 deploy/photo_policy.py check --policy deploy/photo-policy.approved.json
python3 deploy/photo_policy.py apply --policy deploy/photo-policy.approved.json --confirm-approved
dc run --rm --no-deps -T --entrypoint python ops -m poidem.photo_verification_config
dc stop -t 40 api bot
bash deploy/production.sh resume --confirm-local-bot-stopped
dc exec -T api python -m poidem.photo_verification_config
dc ps
curl --fail --silent --show-error https://gopoidem.ru/health
dc exec -T bot python /opt/ops/media.py bot-health
```

Если approved.json уже есть, **не копировать шаблон повторно**, отредактировать
имеющийся после проверки версии. При изменении текста/сроков нужна новая версия.
Ожидание: диагностика ops и фактического api — collection_ready=true, только
bool/имена полей, exit0. Apply меняет только 6 policy-полей, остальные строки env
сохраняются. Поля: ENABLED=true, POLICY_APPROVED=true, CONSENT_VERSION/TEXT,
PENDING_HOURS и REVIEWED_RETENTION_HOURS. CHALLENGE_SECONDS/ATTEMPTS_PER_DAY
сохраняются; Compose defaults600/3. Изменённый Compose env при resume пересоздаёт
**api и bot**; обычный restart не перечитывает env. Web уже обновлён разделом 4,
новая web-сборка для изменения политики не нужна. Новый Python-модуль в ops
приходит из api-образа; Pillow/FastAPI/aiogram уже в lock, новых библиотек нет.

Удаляются **проверочное селфи и отдельная копия фото анкеты**, не основное Photo.
Снимки хранятся в private-media. При reviewed0 ссылки закрываются в транзакции
решения, файлы ставятся в прежнюю MediaDeletion. При expiry/отзыве/замене фото —
тот же механизм. Cleanup API запускается каждые30с, по100 пользователей, удаление
повторяется при сбое; это не гарантия физического удаления ровно в секунду решения.
Нет отдельного worker/cron. Следить за media_cleanup_unavailable/media_cleanup_retry.
Существующие заявки сохраняют собственные согласие/сроки. Селфи/проверочные копии
не входят в стандартный media backup/CSV/облачную отчётность; metadata согласия
и решения находится в БД до удаления аккаунта и может оставаться в обычных копиях.

Отключить **только новый сбор**, сохраняя статус/отзыв/модерацию актуальных заявок:

```bash
python3 deploy/photo_policy.py disable
dc stop -t 40 api bot
bash deploy/production.sh resume --confirm-local-bot-stopped
dc exec -T api python -m poidem.photo_verification_config
```

Ожидание: collection_ready=false/exit2; не стирать policy/version/снимки вручную,
не обнулять сроки старых заявок. Exit2 здесь ожидаем, health при этом должен быть200.

## 6. Ручная приёмка и окончание окна

Два настоящих аккаунта, HTTPS, кнопка Mini App рабочего бота. B сохраняет основное
фото → явное согласие → камера/жест → просмотр/пересъёмка → отправка. A с ролью
owner открывает /admin → Модерация → актуальную заявку B → сравнивает → одобряет.
У B появляется актуальная отметка. При require_photo завершается только связанное
требование, другая независимая мера остаётся. Свои фото owner не подтверждает.
Проверить отзыв согласия, замену фото (отметка исчезает), отказ камеры/Back на
Android/iPhone. Недоставка бота не скрывает статус и исправление в приложении.
Проверки эмуляции не считаются физической приёмкой камеры Telegram.

Только после успеха вернуться к прежнему активному расписанию:

```bash
test ! -f "$BASELINE/timer-was-active" || sudo systemctl start poidem-backup.timer
```

## Отдельно: неудачный выпуск и восстановление

**После0021 старый образ на этой БД не запускать.** Нет Alembic downgrade.
Остановить api/bot, сохранить новые данные для разбора без перезаписи прежней
внешней копии. Откат означает потерю изменений после снимка — решение оператора.
До миграции возврат старого кода допустим только после проверки, что схема
реально0020; не делать reset в грязном checkout. Сохранены OLD_SHA/tag/image IDs.

После миграции восстановление выполнять в **отдельном чистом checkout OLD_SHA,
новом Compose project/пустых DB и media**, старым образом и старыми ops той же
ревизии. Не восстанавливать поверх существующих volumes и не выполнять down -v.
Точный регламент подготовки пустых volumes/прав/TLS —
[PRODUCTION_DEPLOYMENT.md](PRODUCTION_DEPLOYMENT.md), [LOCAL_BACKUP_WINDOWS.md](LOCAL_BACKUP_WINDOWS.md).
Age identity остаётся на ноутбуке; расшифрованный и проверенный kit переносит
оператор только по защищённому SSH в закрытый recovery-каталог.

Создать recovery checkout, не трогая рабочие volumes/checkout. Этот блок
выполняется только при принятом оператором решении восстановить старую копию:

```bash
cd /srv/poidem
BASELINE=$(cat deploy/releases/d80-baseline.path)
ORIGINAL_PROJECT=$(python3 deploy/configure.py public-value COMPOSE_PROJECT_NAME)
docker compose --project-name "$ORIGINAL_PROJECT" --env-file deploy/production.env -f compose.production.yaml stop -t 40 api bot
OLD_SHA=$(cat "$BASELINE/sha")
OLD_TAG=$(cat "$BASELINE/release-tag")
RECOVERY_PROJECT="${ORIGINAL_PROJECT}-recovery-$(date -u +%Y%m%d%H%M%S)"
RECOVERY="$BASELINE/recovery-worktree"
test ! -e "$RECOVERY"
(umask 022; git worktree add --detach "$RECOVERY" "$OLD_SHA")
install -m 600 "$BASELINE/production.env" "$RECOVERY/deploy/production.env"
mkdir -p "$RECOVERY/deploy/letsencrypt" "$RECOVERY/deploy/acme/.well-known/acme-challenge"
ln -s /srv/poidem/deploy/letsencrypt/live "$RECOVERY/deploy/letsencrypt/live"
ln -s /srv/poidem/deploy/letsencrypt/archive "$RECOVERY/deploy/letsencrypt/archive"
chmod 755 "$RECOVERY/deploy/acme" "$RECOVERY/deploy/acme/.well-known" "$RECOVERY/deploy/acme/.well-known/acme-challenge"
printf 'ok\n' > "$RECOVERY/deploy/acme/.well-known/acme-challenge/health"
chmod 644 "$RECOVERY/deploy/acme/.well-known/acme-challenge/health"
for image in "poidem-api:$OLD_TAG" "poidem-web:$OLD_TAG"; do
  expected=$(awk -v image="$image" '$2==image{print $3; exit}' "$BASELINE/images.txt")
  test -n "$expected"
  test "$(docker image inspect --format '{{.Id}}' "$image")" = "$expected"
done
cd "$RECOVERY"
python3 deploy/configure.py set-project "$RECOVERY_PROJECT"
python3 deploy/configure.py set-release "$OLD_TAG"
mkdir -m 700 deploy/releases
```

Старый образ/ops и стабильные Fernet/B2 ID/pin сохранены, Compose сам создаёт
**новые** именованные volumes по новому project. TLS только read-only связь с
прежними сертификатами, без копирования приватных ключей. Если образы утрачены,
не подменять их непроверенной сборкой. Закрытый распакованный kit оператор
переносит с ноутбука по SSH в закрытый каталог; age identity не передаётся.

```bash
# Здесь DC относится ТОЛЬКО к recovery project, writers остановлены.
RECOVERY_PROJECT=$(python3 deploy/configure.py public-value COMPOSE_PROJECT_NAME)
DC=(docker compose --project-name "$RECOVERY_PROJECT" --env-file deploy/production.env -f compose.production.yaml)
dc() { "${DC[@]}" "$@"; }
dc up -d --wait db
JOURNAL_ID=$(python3 -c 'import sys; sys.path.insert(0,"deploy"); from configure import read_env; print(read_env()["ERASURE_B2_JOURNAL_ID"])')
dc run --rm --no-deps -T ops restore-b2-journal --expected-journal-id "$JOURNAL_ID" --confirm-writers-stopped
read -r -p 'Absolute private snapshot directory from verified kit: ' SNAPSHOT
bash deploy/production.sh restore "$SNAPSHOT" --confirm-empty-target
dc run --rm --no-deps -T -v "$SNAPSHOT:/restore:ro" ops reconcile-erasure --reference /restore/erasure-reference.json --confirm-journal-current
dc run --rm --no-deps -T ops verify-erasure --confirm-journal-current
```

Актуальность берётся из **текущего независимого B2**, а не journal.tar из старой
копии/ноутбука. Если нет текущего журнала/ключей/валидной цепочки — STOP. Не менять
journal_id/Fernet, не подделывать ACK/EXTERNAL_READY и не снимать gate ради старта.
Проверить реальные удаления после снимка, приватные медиа, роли, отзыв сессий и
подавленный старый outbox. После настоящей проверки оператор переносит marker
в журнал приёмки и запускает recovery stack; verify-erasure выполняется снова:

```bash
read -r -p 'Only after erasure/media/roles/session/outbox checks type REVIEWED: ' answer
test "$answer" = REVIEWED
test -f deploy/releases/restore-review-required
mv deploy/releases/restore-review-required deploy/releases/restore-review-accepted
# Освободить80/443 у остановленного исходного приложения только теперь.
docker compose --project-name "$ORIGINAL_PROJECT" --env-file /srv/poidem/deploy/production.env -f /srv/poidem/compose.production.yaml stop web
bash deploy/production.sh resume --confirm-local-bot-stopped
dc ps
curl --fail --silent --show-error https://gopoidem.ru/health
dc exec -T bot python /opt/ops/media.py bot-health
```

Сохранённые новые данные/прежние volumes не удалять. Не возобновлять исходный
bot параллельно с recovery bot. Если проверка не завершена — marker остаётся.
Это отдельное восстановление, а не команда переключения образа/автоматический откат.
