# Этап 13.2 — уведомления администрации и внешние копии

**Дополнение D77:** обязательность второго SSH-хоста для journal отменена.
Поддержан [Backblaze B2](BACKBLAZE_JOURNAL_SETUP.md) с исходным ID/ключами,
COMPLIANCE и проверкой всех версий. SSH ниже — совместимая альтернатива.
DB/media остаются локальными full kit по [D76](LOCAL_BACKUP_WINDOWS.md),
периодическое скачивание не заменяет свежий независимый journal.
Реальная приёмка B2 пока не выполнена, production-ready не подтверждён.

Подготовка выполнена локально, без подключения к VPS или хранилищу. Настоящие
внешние копии и production-таймеры **не включены**. Текущая схема: **0020, 44 таблицы**.
Категории, фотографии, встречи, приватность и пользовательские сценарии прежние.

## Что подтверждено, что требует внешней настройки

Подтверждены ежедневная сводка в 10:00 Europe/Moscow, добровольная подписка
moderator/admin/owner, отдельные срочные обращения, один прежний бот/outbox,
ежедневные зашифрованные копии БД и разрешённых медиа на независимый SSH-хост,
14 дней обычных копий и обязательная сверка удалений после restore.

Не определены настоящий хост/оператор хранилища, его ключи и отпечатки, offline
хранитель age identity, окончательный срок минимальных квитанций журнала удалений
и правовые сроки исполнения заявок. Их не заменяют тестовые значения. Признака
«критично по решению сотрудника» сейчас нет: новый процесс не вводится.

## Уведомления

В `/admin` сотрудник раскрывает **«Уведомления модерации»** и включает
**«Получать уведомления модерации в Telegram»**. Изначально выключено. Требуются
активная роль с moderation permission, начатый личный диалог с прежним ботом
и включённые общие уведомления. Аналитик и обычный пользователь доступа не имеют.
При снятии роли подписка сбрасывается; возвращение роли не включает её заново.

API: `GET /api/v1/admin/notification-settings` и
`PUT /api/v1/admin/notification-settings` с `{enabled, expected_version}`.
Запись использует прежние session/Origin/CSRF/context, team lock и аудит.
Миграция `0020_moderation_notifications` добавляет только два поля в `users`:
`moderation_notifications_enabled`, `moderation_notifications_since`.

Пример сводки (заголовок в Telegram жирный):

```text
Задачи модерации
Проверка фото: 2
Проверка мест: 3
Каталог мест: 1
Жалобы: 2
Отзывы требуют внимания: 1
Удаление аккаунтов: 1

Всего: 10
[Открыть админку]
```

Считаются только текущие задачи одним SQL-снимком:

- Фото: отправленные pending, действующее согласие/материалы, неистёкший срок,
  текущие photo_id/revision/content_version анкеты.
- Места планов: pending в published/closed, без архивных планов и удалённых анкет.
- Каталог: существующие PublicPlace со статусом pending.
- Жалобы: pending; отзывы: уже отмеченные review_attention с разрешённым доступом,
  без legacy-private; удаления: requested/reviewing/escalated/processing.
  Clarification ждёт пользователя и в работу сотрудника не включается.

При истечении материалов фото в ближайшие сутки добавляется отдельная строка.
Это срок хранения материалов, **не юридический SLA**. Истёкшие фото не выдаются
за задачи, которые ещё можно проверить. Неутверждённые сроки заявок не показываются.
Число срочных/истекающих задач не прибавляется повторно к итогу.

Срочно отправляется только **новая** жалоба существующей категории
`danger` — «Опасное поведение», созданная после включения подписки:

```text
Срочное обращение
Новая жалоба категории «Опасное поведение»
Требуется проверка сотрудником
[Открыть админку]
```

Обычные жалобы, отдельные слова, новые фото и адреса мгновенную рассылку не вызывают.
Имена, тексты жалоб/отзывов, снимки и контакты в сообщения не попадают. Кнопка
открывает прежний защищённый `admin?section=moderation`, а не публичную карточку.

### Время, повторы и ошибки

Прежний worker одного bot-процесса проверяет расписание каждые 30 секунд.
Время берётся на сервере. Актуальная правка D78: утренний снимок фиксируется в
10:00 МСК (первый tick прежнего worker в течение этой минуты), включая пустое утро.
Обычные задачи, появившиеся позже, ждут следующего утра. Если worker пропустил
утреннюю минуту и снимок неизвестен, в этот день сводка не создаётся. При retry
проверяются только всё ещё открытые задачи зафиксированного снимка; новые дневные
задачи в него не добавляются. Нулевые строки скрыты, пустых сообщений нет.
После восстановления БД день восстановления пропускается: старый снимок не доказывает,
что сводка этого дня не была отправлена позже. На следующий день расписание обычное.

Уникальные `notification_jobs.event_key`: день+получатель либо жалоба+получатель.
Неперсональная отметка утренней проверки — в прежней analytics_events с уникальным
ключом дня; идентификаторы задач снимка — только в прежнем служебном entity_ref
notification_jobs, без фото, имён, жалоб, чатов и контактов в Telegram-сообщении.
Перед отправкой повторно проверяются роль, подписка, bot binding, актуальность дня
и открытой задачи; настройка/снятие роли сериализованы с отправкой прежним team lock.
Уже выполняющуюся передачу нельзя отозвать задним числом. Отключение запрещает следующие.
Повторы 429 используют прежний retry. Перед вызовом Telegram фиксируется транспортная
резервация; неоднозначный сетевой исход не пересылается вслепую. Без поддержки
идемпотентности Telegram нельзя одновременно гарантировать доставку и отсутствие дубля:
здесь при неоднозначности приоритет у отсутствия повторной сводки. Состояние видно в outbox.

Владелец получает отдельное краткое **«Резервная копия не завершена»** с переходом
в `admin?section=system`, через прежний outbox, с дедупликацией по операции.
Подписка на сводки для этого не требуется; общие настройки бота сохраняются.
Если Docker/БД/бот недоступны, сообщение не гарантировано: нужен независимый контроль
systemd failure и свежести копий на хранилище, а не обещание Telegram-доставки при отказе VPS.

## Как работает backup

Прежний `production.sh scheduled-backup` и operation lock сохранены. Перед остановкой
writers проверяется подтверждённое состояние журнала. Затем API/бот останавливаются,
создаются согласованные pg_dump и allowlist медиа; временные селфи и закрытые карточки
удалённых анкет не входят в архив. Проверяются dump и SHA256 трёх файлов, приложение
возобновляется до сетевой передачи. Tar шифруется age публичным recipient, передаётся
по pinned SSH, получатель сверяет длину/SHA256 и фиксирует неизменяемый файл с квитанцией.
Только после ACK выполняется локальная очистка старше 14 дней.

Новый SSH forced-command — ограничение транспорта прежнего backup, не второй сервис
резервирования. Ключ приложения умеет только `put NAME SIZE SHA`; shell, SFTP, удаление,
перезапись и forwarding недоступны. Повтор **того же шифротекста** идемпотентен.
Удалённая очистка 14-дневных копий выполняется отдельным root-таймером на хранилище,
к которому ключ VPS не имеет доступа. Отсчёт — первое успешное получение, не изменяемое
именем файла или повторной загрузкой. `BACKUP_APPEND_ONLY_APPROVED=false` блокирует
запуск до проверки этой настройки. Это защищает от ключа приложения, но не от root
самого хранилища; его оператор/аккаунт/площадка должны быть независимыми от VPS.

### Независимый журнал удалений

Перед стиранием данных encrypted receipt + anchor должны быть подтверждены внешним
хранилищем отдельным ключом. При ошибке запрос остаётся processing, данные не стираются.
Прежний журнал/версии/правила D73 сохранены. Подтверждение неизменного индекса кэшируется
в зашифрованной `.mirror-ack`; новая квитанция требует нового ACK. При restore выполняется
принудительная внешняя проверка, кэш её не заменяет.

Получатель хранит монотонный head/sequence и множество хешей квитанций для фиксированного
journal_id; более старый/изменённый журнал отклоняется. Внешняя копия содержит encrypted
anchor/receipts и неперсональный manifest, **без Fernet-ключей**. Журнал не включается
в обычный snapshot. Возвращение старой БД без актуального журнала/сверки блокирует запуск.

Два стабильных Fernet-ключа запечатываются отдельно `seal_recovery_keys.py` через age:
только ERASURE_JOURNAL_KEY, ERASURE_HOLD_KEY и journal_id. Telegram/БД/SSH секреты туда
не добавляются. Age private identity хранится offline, не на рабочем VPS. Восстановление
требует и актуального журнала, и этих ключей. Конечный TTL минимальных квитанций не
утверждён: автоматической очистки журнала нет; 14-дневная очистка к нему неприменима.

## Подключение после разрешённого развёртывания

Ниже **будущие команды Ubuntu**, здесь они на реальных серверах не выполнялись.
Базовые домен/TLS/production.env/owner описаны в [развёртывании](PRODUCTION_DEPLOYMENT.md).
Не печатать compose config/inspect/env целиком. Не включать таймер до пунктов проверки.

### 1. Независимый SSH-хост

Нужны другой сервер/аккаунт, дисковая квота, администратор, стабильный host key,
отдельные ключи загрузки daily и journal. На нём установить публичные скрипты
из этого проверенного checkout, например через отдельную учётную запись оператора:

```bash
sudo apt-get update
sudo apt-get install -y python3 openssh-server
sudo useradd --create-home --shell /bin/sh poidem-store
sudo passwd -l poidem-store
sudo install -d -o root -g root -m 755 /opt/poidem-storage /etc/ssh/authorized_keys
sudo install -m 644 deploy/backup_receiver.py deploy/storage_retention.py /opt/poidem-storage/
sudo install -d -o poidem-store -g poidem-store -m 700 /srv/poidem-storage/daily /srv/poidem-storage/journal
sudo install -o root -g root -m 644 /dev/null /etc/ssh/authorized_keys/poidem-store
sudoedit /etc/ssh/authorized_keys/poidem-store
```

Две строки authorized_keys (подставить **публичные** ключи; journal_id получается
в пункте 3; до этого его строку не включать):

```text
restrict,command="/usr/bin/python3 /opt/poidem-storage/backup_receiver.py --root /srv/poidem-storage/daily --kind backup" ssh-ed25519 PUBLIC_DAILY_UPLOAD_KEY
restrict,command="/usr/bin/python3 /opt/poidem-storage/backup_receiver.py --root /srv/poidem-storage/journal --kind journal --journal-id ORIGINAL_JOURNAL_UUID" ssh-ed25519 PUBLIC_JOURNAL_UPLOAD_KEY
```

В отдельном `/etc/ssh/sshd_config.d/poidem-storage.conf`:

```text
Match User poidem-store
    AuthorizedKeysFile /etc/ssh/authorized_keys/poidem-store
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    PermitTTY no
    AllowTcpForwarding no
    X11Forwarding no
Match all
```

Ключи лежат в root-owned файле вне home загрузчика; у poidem-store нет sudo,
других ключей или произвольного входа. Для locked password убедиться, что выбранная
PAM-конфигурация Ubuntu допускает public-key вход; проверять именно forced-command,
не открывать парольную авторизацию. Семантика `restrict`, `command` и
`SSH_ORIGINAL_COMMAND` — [официальный OpenSSH](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT).

```bash
sudo sshd -t
sudo systemctl reload ssh
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Последний отпечаток сверить по независимому каналу. Копирование `ssh-keyscan`
без сверки не подтверждает подлинность. Не менять рабочий SSH вход оператора.

### 2. Рабочий VPS: ключи и шаблоны

```bash
cd /srv/poidem
sudo apt-get install -y age openssh-client
install -d -m 700 "$HOME/.ssh"
ssh-keygen -t ed25519 -f "$HOME/.ssh/poidem-backup-upload_ed25519" -N ''
cp deploy/ssh-backup.config.example "$HOME/.ssh/backup_config"
chmod 600 "$HOME/.ssh/backup_config"
```

Сохранить проверенный host key в `$HOME/.ssh/poidem-backup_known_hosts`; поправить
HostName/Port в backup_config. Public .pub передать администратору хранилища.
На offline машине оператора создать age identity и recipients через `age-keygen`;
на VPS передать **только public recipients**, например `/etc/poidem/backup-recipients.txt`.

Для журнала создать отдельную закрытую папку `/etc/poidem/journal-ssh` и ключ
upload_ed25519 (600), config из `deploy/ssh-journal.config.example` (600), known_hosts
со сверенным host key (600). Файлы принадлежат deploy и недоступны другим пользователям.
Никогда не копировать в Git. Backup и journal ключи не взаимозаменяемы.

```bash
sudo install -d -o deploy -g deploy -m 700 /etc/poidem/journal-ssh
ssh-keygen -t ed25519 -f /etc/poidem/journal-ssh/upload_ed25519 -N ''
cp deploy/ssh-journal.config.example /etc/poidem/journal-ssh/config
chmod 600 /etc/poidem/journal-ssh/config
```

Заполнить HostName/Port, сохранить проверенный known_hosts. Дешифрующий age ключ
создаётся **на offline машине оператора**, например `age-keygen -o recovery-identity.txt`;
`age-keygen -y recovery-identity.txt > backup-recipients.txt` выдаёт только public recipient.

### 3. Инициализация нового журнала и SSH volume

Сначала собрать проверенный release, запустить только БД и применить миграции
существующим migrator из инструкции production. На **первой пустой установке**:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml up -d --wait db
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm -T migrate
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops init-erasure-journal
```

Команда печатает только initialized/journal_id, не ключи. При обновлении/restore
повторная инициализация запрещена. Передать journal_id в вторую строку forced-command.
Переменные `COMPOSE_PROJECT_NAME`/`RELEASE_TAG` ниже прочитать безопасной командой,
не через source секретного env:

```bash
PROJECT=$(python3 deploy/configure.py public-value COMPOSE_PROJECT_NAME)
RELEASE=$(python3 deploy/configure.py public-value RELEASE_TAG)
docker volume create "${PROJECT}_journal-ssh"
docker run --rm --network none --user 0 --entrypoint sh \
  --mount type=bind,src=/etc/poidem/journal-ssh,dst=/source,readonly \
  --mount "type=volume,src=${PROJECT}_journal-ssh,dst=/target" \
  "poidem-api:${RELEASE}" -c \
  'cp /source/config /source/upload_ed25519 /source/known_hosts /target/; chown -R 10001:10001 /target; chmod 700 /target; chmod 600 /target/*'
```

Volume смонтирован read-only только в API/ops, бот доступа не получает.
В `deploy/production.env` защищённым редактором:

```dotenv
ERASURE_JOURNAL_SSH_CONFIG=/run/poidem/journal-ssh/config
ERASURE_JOURNAL_SSH_HOST=poidem-journal
ERASURE_JOURNAL_EXTERNAL_READY=true
```

Это декларация оператора, не доказательство доступности. Проверить реальную запись
и актуальный head до старта; ошибка должна блокировать запуск:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops verify-erasure --confirm-journal-current
```

Убедиться на хранилище в появлении head и архива. API/бот ещё не запускать до
закрытия остальных условий production. При смене ключа не менять стабильные Fernet.

### 4. Отдельная копия ключей

```bash
install -d -m 700 deploy/releases
python3 deploy/seal_recovery_keys.py --env-file deploy/production.env \
  --recipients /etc/poidem/backup-recipients.txt \
  --journal-id ORIGINAL_JOURNAL_UUID --output deploy/releases/recovery-keys.age
```

Перенести зашифрованный файл в независимое защищённое хранилище через операторский
доступ, отдельный от двух upload-ключей. Проверить расшифровку offline в файл 600,
не stdout; сохранить доступы/ответственного. В обычные 14-дневные архивы ключи не входят.

### 5. Проверка одной копии и восстановление

```bash
cp deploy/backup.env.example deploy/backup.env
chmod 600 deploy/backup.env
```

Заполнить recipients/SSHconfig/alias и фактический remote directory. Только после
проверки restricted key установить `BACKUP_POLICY_APPROVED=true`,
`BACKUP_APPEND_ONLY_APPROVED=true`. Оба retention строго14.
Проверка конфигурации не делает сетевого запроса:

```bash
python3 deploy/scheduled_backup.py --check --env-file deploy/backup.env
python3 deploy/scheduled_backup.py --env-file deploy/backup.env
```

Вторая команда предназначена для уже запущенного разрешённого release, API и одного
bot polling; не запускать параллельно с локальным ботом. Убедиться в успешном ACK
и server receipt. При сетевом сбое повторить **тот же файл**, сверяемый с `.sha256`:

```bash
python3 deploy/scheduled_backup.py --env-file deploy/backup.env --retry-archive /srv/poidem/backups/SELECTED.tar.age
```

Независимый оператор забирает archive + актуальный journal/head своим доступом,
не upload-ключом. В изолированном проекте с совместимым image/schema:

1. Расшифровать archive через offline age identity, проверить tar и SHA256SUMS.
2. Забрать именно файл из текущего `.journal-head.json`, проверить его SHA256
   относительно head, сохранить head/sequence в доказательство. Старый snapshot
   журнала не подставлять. При недоступности независимого head запуск не разрешён.
3. Из проверенного journal tar восстановить только `.anchor` и UUID.receipt
   в пустой защищённый erasure-journal volume, без manifest и без новых initialize.
   Receiver уже проверяет состав tar/типы/пути; повторно сверить имена до распаковки.
4. Восстановить стабильные ключи из recovery-keys.age в защищённый env изолированной
   среды, не выводить их. Фактический `journal_id` обязан совпасть.
5. Выполнить прежний restore и принудительную reconcile из
   [BACKUP_RECOVERY.md](BACKUP_RECOVERY.md). API/бот остаются остановлены;
   old sessions/callback отозваны, pending outbox не рассылается. Внешний receiver
   отклонит откат набора квитанций даже при ручном выборе устаревшего tar.
6. Проверить удалённого пользователя, разрешённые media, роли/чат другой стороны,
   затем ручную приёмку restore gate. Не удалять marker ради запуска.

Повторять такой drill после изменений схемы/backup и периодически по регламенту
оператора. Период проверочного восстановления надо закрепить перед пилотом;
новое производственное расписание без согласования не добавлено.

### 6. Таймеры — только после успешной реальной проверки

На независимом хранилище (root, скрипт retention работает только с daily):

```bash
sudo install -m 644 deploy/systemd/poidem-storage-retention.service deploy/systemd/poidem-storage-retention.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now poidem-storage-retention.timer
```

На рабочем VPS (правильные пути `/srv/poidem`, пользователь deploy):

```bash
sudo install -m 644 deploy/systemd/poidem-backup.service deploy/systemd/poidem-backup.timer deploy/systemd/poidem-backup-alert.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now poidem-backup.timer
systemctl list-timers poidem-backup.timer
systemctl status poidem-backup.service
journalctl -u poidem-backup.service -u poidem-backup-alert.service --since today
```

Backup — ежедневно03:30UTC с jitter до15минут, Persistent=true. Очистка на внешнем
хосте —04:30UTC. Владелец должен начать диалог с ботом/не отключить уведомления.
Независимый монитор должен проверять дату server receipt и неуспех systemd,
поскольку падение всего рабочего VPS не диагностируется его же Telegram worker.

## Локальные проверки и ограничения

Windows PowerShell, не обращается к VPS:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_moderation_notifications.py backend/tests/test_remote_backup_stage132.py backend/tests/test_scheduled_backup.py -q
.\backend\.venv\Scripts\python.exe -m ruff check backend deploy scripts
Push-Location frontend
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build
npm.cmd run test:production -- tests/moderation-notifications.spec.ts tests/admin-dashboard.spec.ts tests/admin-management.spec.ts tests/admin-drawer.spec.ts tests/account-erasure.spec.ts
Pop-Location
.\backend\.venv\Scripts\python.exe scripts/run_erasure_restore_drill.py --confirm-synthetic-standalone-project
```

Повторяемый transport drill после команды выше (она собирает базовый test-image).
Копируются только перечисленные исходники, не env/фото/данные; контейнер во время
проверки имеет `--network none`, SSH работает только на loopback внутри него:

```powershell
$context = Join-Path $PWD '.local/stage132/transport-context'
$proof = Join-Path $PWD '.local/stage132/transport-proof'
New-Item -ItemType Directory -Force $context,$proof | Out-Null
Copy-Item -LiteralPath scripts/backup_transport_drill.py,deploy/scheduled_backup.py,deploy/backup_receiver.py,deploy/storage_retention.py,deploy/configure.py,deploy/seal_recovery_keys.py -Destination $context
@'
FROM poidem-stage13-drill:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends age openssh-server && rm -rf /var/lib/apt/lists/*
COPY *.py /opt/
ENV POIDEM_SYNTHETIC_BACKUP_DRILL=1
CMD ["python", "/opt/backup_transport_drill.py"]
'@ | Set-Content -Encoding UTF8 (Join-Path $context 'Dockerfile')
docker build --tag poidem-stage132-transport:local $context
docker run --rm --network none --memory 512m --pids-limit 128 --mount "type=bind,source=$proof,target=/proof" poidem-stage132-transport:local
```

Проверено30.11.2026:

- Связанные backend-регрессии: **197 passed**, без skip. После последних изменений
  journal cache/restore-day и проверок целостности — **85 passed**; дополнительные
  проверки закрытых urgent и forced freshness — **34 passed**. Наборы пересекаются,
  их числа не являются размером полного pytest проекта.
  Финальная проверка повторной подписки/старых urgent — **27 passed**;
  отдельные регрессии accounts/admin dashboard — **41 passed**.
- Ruff, TypeScript, ESLint и production build прошли. Chromium административные
  регрессии — **24 passed**; WebKit iPhone/Android Chrome подписка — **4 passed**.
  Проверена ширина320/360/390/430/1366/1920 без переполнения.
- Реальный изолированный Docker pg_dump/pg_restore с head0020: startup gate,
  сверка удалений, fresh registration, сохранение анкеты/истории второго участника.
  Доказательства `.local/stage131/drill-20261130093712cde8/result.json`.
- Отдельный Linux-контейнер без внешней сети: age1.2.1, повреждение отвергнуто,
  реальные loopback SSH/forced-command, SHA/ACK, идемпотентный retry, запрет delete,
  подмена host key отклонена, отдельная очистка14дней, selective sealing ключей.
  Доказательства `.local/stage132/transport-proof/backup-transport.json`.
- Локальная рабочая БД: закрытая копия до миграции, upgrade0020 и Alembic check
  без новых операций,44таблицы; health/Vite/proxy200, приватный API без сессии401,
  heartbeat единственного bot polling/worker актуален.
  Отдельный синтетический `docker compose config` прошёл: DB/API/bot без public
  ports, journal-ssh только API/ops read-only, production-контейнеры не запускались.
- Аудит478файлов/977исторических объектов: совпадений шаблонов секретов0.
  Сохраняется прежний блокер публикации22tracked review, файлы и история не менялись.
  Проверка шаблонов не заменяет ручную проверку персональных данных.

JUnit: `.local/stage132/backend.xml`, `core-final.xml`, `notifications-final.xml`,
`resubscribe.xml`, `accounts.xml`, `frontend.xml`, `devices.xml`.
Новые сообщения проверены FakeBot, не настоящей рассылкой.
Реальный Telegram для
новых staff-сводок, физический WebView и настоящее внешнее SSH-хранилище пока не проверены.
Это не разрешение production-деплоя: остаются домен/секреты/права/юридические документы,
off-host, ручная приёмка и проверка Git/review-материалов.
