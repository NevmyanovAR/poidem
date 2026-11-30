# Независимый журнал удалений в Backblaze B2

**Исправление Native API v4:** ограничения читаются из
`apiInfo.storageApi.allowed`: `capabilities`, `namePrefix`, `buckets` с `id/name`.
`apiUrl` остаётся непосредственно в `storageApi`, как в
[официальном контракте v4](https://www.backblaze.com/apidocs/b2-authorize-account).
Общий разбор используется runtime preflight и тестовым ключом с deleteFiles;
старые bucketId/bucketIds в ответе authorize не принимаются. Параметр bucketIds
у create_key и bucketId у list_buckets относятся к другим операциям и сохранены.
Неожиданная структура даёт B2_AUTH_RESPONSE/B2_RESPONSE без ответа API/секретов.
После исправления:79целевых pytest успешно, Ruff успешно. Реальный integration
скрипт агентом не запускался; он готов к ручному повтору по разделу6.

## Статус и границы

Реализован транспорт `b2_s3` прежнего журнала D73. SSH сохранён для совместимости.
Схема PostgreSQL остаётся0020/44таблицы, frontend/Telegram UX не менялись.
По сообщению владельца на `gopoidem.ru` уже подготовлены PostgreSQL, TLS и локальный
журнал **37eeb5f9-df06-4d2d-81c1-496acc8099eb**. Мы к VPS не подключались и это
состояние удалённо не проверяли. API/бот этим этапом не запускаются.

Код и изолированные проверки подготовлены. **Успешная полная реальная B2-проверка
ещё не подтверждена**: пользователь сообщил об остановке на preflight с KeyError,
а Object Lock и versioning прошли отдельную диагностику. Ключи агенту не передавались.
До успешной live-проверки ниже и реального
connect/verify production-ready не объявляется. Никаких флагов готовности на VPS
автоматически не изменено.

В B2 попадают только подписанная цепочка и прежние encrypted receipts удаления:
минимальные UUID/хеши/ссылки, необходимые для повторного стирания после restore.
Анкеты, фотографии, чаты, PostgreSQL, полные backup и ключи туда **не загружаются**.
Обычные копии остаются локальными age-архивами с согласованным сроком14дней
и ручным скачиванием на Windows по [D76](LOCAL_BACKUP_WINDOWS.md).

## Почему это защищает от отката

`journal_remote.mirror()` выбирает SSH либо B2. Порядок прежний:
processing в PostgreSQL → локальная encrypted receipt → внешний ACK → wipe/commit
→ очистка файлов. Ошибка B2 оставляет processing и не разрешает необратимое wipe.

B2 namespace: `poidem-journal/<journal_id>/records/<20-значный номер>.json`.
Первый genesis содержит хеш/число импортируемых квитанций. Каждый следующий узел
связан SHA256 с предыдущим и аутентифицирован отдельным purpose-HMAC, полученным
из **существующего** Fernet-ключа. Receipt дополнительно сохраняет прежнюю Fernet
аутентификацию. Хеш genesis закрепляется отдельно в production.env и offline копии.
Один перезаписываемый JSON/ETag источником истины не является.

Каждая проверка читает **все версии** через ListObjectVersions, оба pagination
marker, GetObject с явным VersionId и отдельный GetObjectRetention. Повторный обход
контролирует изменение границы во время чтения. Неизвестные/повторяющиеся страницы,
разрывы, неверные подписи, другая ветка, чужой ID, delete marker или недостаточная
защита блокируют проверку. Идентичные повторные версии допустимы; разные данные
одного номера считаются конфликтом. Не выбирается «самая новая на вид» ветка.
Контракт версий: [официальный ListObjectVersions](https://www.backblaze.com/apidocs/s3-list-object-versions).

У записи есть подписанный `protected_until`. Он не уменьшается вдоль цепочки.
**Перед добавлением** узла все существующие версии продлеваются до его горизонта;
после записи повторно проверяются. Поэтому удалённый хвост не может легально истечь,
пока оставшийся подписанный префикс ещё считается действующим. Старый снимок с
более коротким журналом обнаруживается независимым чтением, локальный pin также
проверяет уже подтверждённую последовательность. Истёкший подписанный горизонт
не объявляется свежим только потому, что оператор поменял retention метаданные.

Поддерживается **один писатель на общем journal volume**, как в существующем
Compose. Flock/Windows lock сериализует API/ops, при первичном подключении дополнительно
используется прежний PostgreSQL team lock. Active-active с разными копиями volume
не поддерживается. Не запускайте восстановленную и прежнюю инсталляции одновременно.
Здесь нет обещания распределённого CAS поверх неподтверждённых conditional PUT.
Несанкционированная запись может заблокировать доступность, но не разрешить тихий откат.

Перед upload сохраняется encrypted intent. Если ответ потерялся, просматриваются
версии и проверяются точные байты, вместо слепого повторного PUT. Авария между upload,
локальным checkpoint и PostgreSQL commit безопасно повторяется. Неполная первичная
синхронизация продолжается только по заранее сохранённому локальному bootstrap intent;
чужой непустой namespace не перезаписывается.

## 1. Аккаунт, регион и private bucket

1. Откройте [Backblaze B2 → Start Free](https://www.backblaze.com/cloud-storage/pricing),
   зарегистрируйте **B2 Cloud Storage**, подтвердите email и включите MFA.
2. Выберите доступный европейский регион, если он подходит вашему аккаунту и
   требованиям проекта. Регион определяется B2 endpoint, а не страной VPS;
   нельзя подставлять `eu-central-003`, если bucket реально создан в другом регионе.
3. В B2 Cloud Storage → Buckets → Create a Bucket задайте уникальное имя,
   например `ВАШЕ-ИМЯ-poidem-journal`, доступ **Private**, Object Lock **Enabled**.
4. Не включайте Lifecycle Rules для этого bucket; не настраивайте скрытие/удаление
   старых версий. Не создавайте вручную файлы/папки в namespace приложения.

Приватность и Object Lock выбираются по
[инструкции создания bucket](https://www.backblaze.com/docs/cloud-storage-create-and-manage-buckets).
Отдельный маленький **тестовый** bucket создаётся ниже; production bucket в тестах не используется.

## 2. COMPLIANCE и срок

В настройках Object Lock включите default retention **COMPLIANCE, 365 days**.
Versioning должен быть Enabled — код проверит это независимо. Governance не подходит.
Если консоль предлагает только включение Object Lock, найдите Default Bucket Retention
в настройках bucket/Lock; не продолжайте до проверки реальных настроек.

365 дней — предложенная стартовая политика, применяемая только после вашего
`--confirm-compliance-365`. Защищённые версии нельзя удалить до срока даже владельцу;
уменьшить COMPLIANCE retention нельзя, продлить можно. Последствия описаны в
[Object Lock](https://www.backblaze.com/docs/cloud-storage-object-lock) и
[PutObjectRetention](https://www.backblaze.com/apidocs/s3-put-object-retention).

365 дней **не являются TTL журнала**. При проверке в последние60дней перед горизонтом
код продлевает все версии и добавляет подписанный renewal ещё на365дней от текущего
момента. Новая квитанция тоже продлевает предыдущие. Прежний cleanup-процесс API
ежедневно выполняет свежую проверку/продление, при ошибке повторяет через5минут
и пишет только стабильный код без секретов. Backup/verify также проверяют журнал.
Если API и backup выключены, оператор должен регулярно выполнять
`verify-erasure --confirm-journal-current`, не дожидаясь expiry. Автоматической
очистки, компактизации или срока14/30дней для журнала нет.

Если система не проверялась дольше горизонта, работа блокируется. Нельзя исправлять
это сменой часов/новым genesis/readiness=true. Нужен разбор сохранённых независимых
доказательств и цепочки; безопасность после промежутка без WORM-защиты не подразумевается.

## 3. Ограниченный Application Key

Production key должен быть ограничен **одним bucket** и точным prefix:

```text
poidem-journal/37eeb5f9-df06-4d2d-81c1-496acc8099eb/
```

Ровно эти capabilities проверяются кодом:

```text
listBuckets,readBuckets,listFiles,readFiles,writeFiles,
readBucketRetentions,readFileRetentions,writeFileRetentions
```

Это чтение конфигурации/версий, запись защищённых узлов и продление retention.
Нет deleteFiles, writeBuckets, writeKeys, bypassGovernance или управления lifecycle.
UI «Read and Write» может дать неподходящий набор — не используйте его вслепую.
В B2 `writeFiles` всё равно позволяет DeleteObject **по имени**, то есть delete marker;
удаление конкретной версии требует deleteFiles. Поэтому приложение проверяет все
версии и явно отклоняет markers. Права сверяются через read-only Native authorize/list
metadata; AWS IAM не требуется. См.
[сопоставление прав](https://www.backblaze.com/docs/cloud-storage-map-iam-policies-and-s3-acls-to-backblaze-b2-access-controls).

Чтобы создать точный набор без секретов в CLI/history, на **Windows-ноутбуке оператора**
используйте подготовленный helper. Нужен существующий creator/master key с writeKeys;
он вводится скрыто, не сохраняется и не переносится на VPS. Не перевыпускайте
уже используемый master key ради этой операции. Bucket ID виден в консоли и не секрет.

```powershell
.\backend\.venv\Scripts\python.exe scripts\create_b2_journal_key.py --bucket-id ВАШ_BUCKET_ID --bucket-name ВАШЕ_ИМЯ-poidem-journal --journal-id 37eeb5f9-df06-4d2d-81c1-496acc8099eb --output .local\b2-production-key.json
```

Скрипт использует [b2_create_key](https://www.backblaze.com/apidocs/b2-create-key),
создаёт только ограниченный ключ, пишет пару в новый игнорируемый файл, не выводит
значения. Посмотрите файл в защищённом редакторе и введите поля в скрытые prompts
на VPS из следующего раздела. Не отправляйте файл/ключи в чат/Git/screenshots;
защитите ACL папки оператора. Creator key приложению не передаётся.

## 4. Endpoint и безопасная настройка VPS

В сведениях bucket скопируйте **S3 Endpoint**, например
`s3.eu-central-003.backblazeb2.com`. Endpoint в конфигурации — с `https://`,
region — `eu-central-003` из этого endpoint. Используется boto31.44.15 и фиксированные
зависимости. SDK не обращается к AWS/EC2 metadata; ключи/endpoint передаются явно.

Следующие команды — **будущие действия оператора**, здесь не выполнялись.
Предполагается уже перенесённый после отдельного review проверенный код,
чистый release checkout и соответствующий RELEASE_TAG. Старый API-образ не содержит
нового транспорта. Commit/push/deploy этим заданием не разрешены и не выполнялись.

```bash
cd /srv/poidem
docker compose --env-file deploy/production.env -f compose.production.yaml stop api bot
python3 deploy/configure.py set-b2 --region ВАШ_РЕГИОН --bucket ВАШЕ_ИМЯ-poidem-journal --journal-id 37eeb5f9-df06-4d2d-81c1-496acc8099eb --confirm-compliance-365
```

Ввести Key ID и Application Key **скрыто**, без export с секретом в history.
Команда меняет только B2-настройки, сохраняет прежние Telegram/DB/Fernet,
не меняет journal_id и не включает готовность. ERASURE_JOURNAL_EXTERNAL_READY
остаётся false: этот старый SSH-флаг не является готовностью B2.
`deploy/production.env` игнорируется Git, права0600. Не печатать env/config/inspect.

API и ops получают B2-поля через отдельную compose mapping; web/frontend/bot/migrate
их не получают. Старый readonly journal-ssh volume может оставаться пустым,
второй VPS/SSH key для B2 не нужны. Не удалять существующий journal volume.

```bash
python3 deploy/configure.py check
docker compose --env-file deploy/production.env -f compose.production.yaml config --quiet
bash deploy/production.sh build
```

Build предполагает проверенный commit/tag, не обходить release_check. Никаких новых
миграций для B2 нет. PostgreSQL должен продолжать работать с прежними данными.

## 5. Подключить существующий журнал

**Не запускать configure init или init-erasure-journal.** Локальный journal уже есть,
ключи прежние. connect дополнительно проверяет БД и ID, не инициализирует их заново:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops connect-b2-journal --expected-journal-id 37eeb5f9-df06-4d2d-81c1-496acc8099eb --confirm-writers-stopped
```

Будут проверены private bucket/правильные capabilities/versioning/COMPLIANCE,
пустой namespace и локальный журнал/известные БД удаления. После подтверждённых PUT
и независимого перечитывания команда печатает только journal_id, genesis_sha256,
sequence, receipts и verified, без секретов. Если прервалась, повторить **тот же**
connect с сохранившимся локальным intent. При конфликте ничего не перезаписывать.

Закрепите **выведенный 64-символьный хеш**, не пример/случайную строку:

```bash
python3 deploy/configure.py set-b2-pin ВЫВЕДЕННЫЙ_GENESIS_SHA256
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops verify-erasure --confirm-journal-current
```

Публичный genesis pin также сохраните offline. Уже закреплённый другой хеш helper
не заменяет. При пустом pin/потере binding/ошибке доступа startup не проходит.

Обновите отдельную offline копию прежних ключей (новое имя, не overwrite):

```bash
python3 deploy/seal_recovery_keys.py --env-file deploy/production.env --recipients /etc/poidem/backup-recipients.txt --journal-id 37eeb5f9-df06-4d2d-81c1-496acc8099eb --output deploy/releases/recovery-keys-b2.age
```

Она содержит существующие Fernet и публичные endpoint/bucket/ID/genesis, без B2
Application Key/master key. Age identity остаётся offline. Локальный full kit D76
также содержит конфигурацию внутри age; формат прежних архивов не сломан.

## 6. Настоящая проверка Object Lock в отдельном bucket

Создайте **другой private bucket**, имя обязательно заканчивается
`-poidem-journal-test`, Object Lock COMPLIANCE **1 day**, без lifecycle.
Используйте **другой UUID**, не production37eeb5f9… и пустой namespace.
Создайте первый ключ helper-командой выше с тестовыми bucket/ID/output.
Второй тестовый ключ создайте с дополнительным `--test-delete-key`: у него будет
deleteFiles, но только в этом тестовом bucket/prefix. В production он не применяется.
Это нужно, чтобы отличить отказ COMPLIANCE от простого отсутствия разрешения delete.

На Windows, только подготовка файла (ключи вне команд/history):

```powershell
Copy-Item deploy\b2-test.env.example .local\b2-integration.env
```

В защищённом редакторе заполнить тестовые параметры. B2_TEST_BUCKET_ACK должен
дословно совпадать с именем **тестового** bucket. Два Application Key вводятся
только в этот игнорируемый файл. Не использовать production.env или production key.

```powershell
.\backend\.venv\Scripts\python.exe scripts\check_b2_integration.py --env-file .local\b2-integration.env --confirm-disposable-test-bucket --confirm-compliance-retention
```

Тест проверит реальный private/versioning/retention, чтение VersionId+SHA256,
запрет удаления защищённой версии обоими ключами, запрет сокращения срока,
продление, новые версии, пагинацию PageSize1 и поведение delete marker.
Он намеренно оставляет маленькие синтетические версии защищёнными минимум сутки,
после продления — сутки+час. **Автоматической очистки нет.** Повтор требует нового
пустого тестового namespace/соответствующих ключей. Все операции только в отдельном
test bucket; успешный отчёт `.local/b2/live-integration.json` создаётся лишь по факту.

Первоначально агент этот реальный тест не запускал. Позднее пользователь сообщил
о неуспешном запуске из-за разбора Native v4; исправление описано в начале документа.
Успешный полный повтор остаётся блокером приёмки COMPLIANCE, эмулятор его не заменяет.

## 7. Запуск приложения после успешных проверок

До этого раздела API/бот должны оставаться остановленными. Остановите локальный
polling настоящего бота самостоятельно. После реального integration-теста,
проверенного connect/pin/verify, offline копии ключей и отдельного разрешения deploy:

```bash
cd /srv/poidem
bash deploy/production.sh resume --confirm-local-bot-stopped
bash deploy/production.sh status
curl --fail --silent --show-error https://gopoidem.ru/health
```

Для уже существующей БД используется resume, **не first-start**. До up прежний
start_app выполняет verify-erasure, API повторяет проверку при startup; ошибка
провайдера/цепочки не обходится. `/health` сам по себе не заменяет полную
проверку журнала командой verify-erasure. Число API/ботов остаётся прежним.
Наличие restore-review-required по-прежнему запрещает resume/update.

## 8. Сбой, ключ потерян, старый backup или локальный журнал утрачен

- B2 временно недоступен: не менять readiness/часы/ID. Заявка processing остаётся
  для повтора, новые необратимые стирания не выполняются. Повтор после восстановления
  связи разрешает потерянный ответ проверкой версий. Не пересоздавать genesis.
- Потерян/отозван Application Key: создать новый ограниченный ключ того же bucket/
  prefix, повторить set-b2 с **тем же** scope (pin/Fernet сохраняются), затем verify.
  Creator/master остаётся у оператора. Компрометация ключа может вызвать DoS/расход;
  немедленно отозвать его, разбирать markers/версии отдельно, не выбирать ветку наугад.
- Нет Fernet или public genesis pin: восстановить из offline age копии. Новый
  случайный ключ/ID не является восстановлением. Если доказательств нет — остановиться.
- Старая PostgreSQL/локальный journal: создать изолированный проект, восстановить
  разрешённые dump/media прежним production.sh restore, который выставляет gate.
  Ввести прежние Fernet, исходные journal_id/pin и новую рабочую пару B2 key.

Текущий remote journal восстанавливается в прежнюю либо пустую локальную папку
отдельной командой, без новых UUID/ключей и без DB wipe на этом шаге:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops restore-b2-journal --expected-journal-id 37eeb5f9-df06-4d2d-81c1-496acc8099eb --confirm-writers-stopped
```

Затем с выбранным snapshot, read-only mount:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T -v "$PWD/backups/SELECTED:/restore:ro" ops reconcile-erasure --reference /restore/erasure-reference.json --confirm-journal-current
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops verify-erasure --confirm-journal-current
```

Проверить минимизацию удалённых пользователей, фото и историю второго участника,
роли и отозванные сессии/outbox. Только после ручной приёмки разрешается снятие
restore-review-required и отдельный resume. При локальных непереданных квитанциях,
конфликте remote, удалённой версии или expiry команда откажет; не стирать файлы/markers
и не ставить другой pin ради старта. COMPLIANCE не заменяет проверку свежести.

## 9. Бесплатные10ГБ и контроль

По [текущему тарифу](https://www.backblaze.com/cloud-storage/pricing) первые10ГБ
storage бесплатны, бесплатный исходящий трафик связан со средним объёмом хранения
(до3× в месяц); дополнительные объёмы/операции могут оплачиваться по тарифу аккаунта.
Не обещается нулевая стоимость при любой нагрузке. Версии и тестовые заблокированные
объекты тоже занимают место. База/фото/age архивы в этот bucket не передаются.

В консоли регулярно проверять bucket size, число версий, usage/transactions и
Caps & Alerts. Задать уведомления оператору и подходящие caps до запуска;
достижение cap может остановить записи журнала и тем самым удаления/старт, это
безопасный отказ, а не повод отключать проверку. Настройка:
[Caps & Alerts](https://www.backblaze.com/docs/cloud-storage-create-and-manage-caps-and-alerts).

В MVP выполняется полный аудит цепочки: O(N) чтений, максимум4096версий/16MiB
прочитанных записей за проверку. При достижении лимита работа блокируется для
отдельного решения по производительности, история не очищается автоматически.
Новые сетевые операции прекращаются после120секунд бюджета одной проверки;
уже начавшийся запрос может добавить свой connect/read timeout. При большой
истории или медленной сети получится безопасный отказ, а не сокращённая сверка.
Для долгого хранения пока нет компактизации; legal/retention политику минимальных
квитанций надо закрепить отдельно с учётом старых копий на ноутбуках.

## 10. Проверки реализации

Локальные команды, без production bucket и без запуска настоящего бота:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_b2_journal.py backend/tests/test_b2_store.py -q
.\backend\.venv\Scripts\python.exe -m ruff check backend deploy scripts
.\backend\.venv\Scripts\python.exe scripts\run_erasure_restore_drill.py --confirm-synthetic-standalone-project --b2-isolated
```

Фактически выполнено в этой доработке:

- Целевой pytest: новые протокол/SDK/configuration и прежние remote backup,
  erasure, recovery, production, scheduled/local backup. Итоговый результат
  **140 passed за54,82секунды**, ошибок/пропусков0;47тестов новых B2-модулей.
  Отчёт `.local/b2/final.xml`; это регрессии выбранной области, не полный suite
  приложения. Включены10параллельных записей протокола и два конкурентных
  HTTP-стирания разных аккаунтов в одну цепочку.
- Ruff по `backend deploy scripts` и `pip check` — успешно.
- Production Compose с синтетическим env и всеми профилями — корректен;
  B2 credentials только API/ops, внутренние DB/API/bot порты не опубликованы.
- Два изолированных Docker-прогона настоящих PostgreSQL pg_dump/pg_restore:
  старый снимок, последующее HTTP-удаление, потеря local journal, восстановление
  того же journal через B2 protocol adapter и прежняя reconciliation. Проверены
  startup gate, отсутствие стёртой идентичности, сохранение анкеты/фото/истории
  второго участника и новая независимая регистрация. Финальное доказательство:
  `.local/stage131/drill-20261130205759e705/result.json`.
- Pattern-аудит:498рабочих файлов и1008Git objects, совпадений секретных шаблонов0.
  Это не сертификат отсутствия персональных данных. Публикационный аудит всё ещё
  отмечает22ранее отслеживаемых материала references/review; они не добавлялись,
  не удалялись и требуют отдельного review перед публикацией. История не менялась.

Отдельный test adapter существует только в test target/standalone drill; production
никогда не принимает файловую эмуляцию вместо B2. Обычный SSH drill/архивы сохранены.
Реальный bucket, COMPLIANCE provider contract и его доступность этим не подтверждаются.
Frontend-проверки не запускались: frontend и дизайн не менялись. Настоящий
Telegram-бот не запускался, production.env/существующие ключи/данные не менялись,
VPS/commit/push/deploy не выполнялись.

## 11. Основные изменённые файлы

- `backend/src/poidem/services/b2_store.py`, `b2_journal.py` — новый транспорт,
  цепочка и retention; `journal_remote.py`, `erasure_journal.py`, `media.py` —
  включение в прежние verify/wipe/backup/cleanup.
- `backend/src/poidem/settings.py`, `backend/pyproject.toml`, `requirements.lock`,
  `.env.example`, `deploy/production.env.example`, `compose.production.yaml` —
  фиксированные зависимости и изоляция настроек.
- `deploy/configure.py`, `deploy/ops/media.py`, `deploy/seal_recovery_keys.py` —
  hidden input, connect/restore того же ID, offline recovery envelope.
- `scripts/create_b2_journal_key.py`, `check_b2_integration.py`,
  `deploy/b2-test.env.example` — операторский ограниченный key и отдельная реальная
  проверка B2. Создание ключа/доступ к B2 автоматически не выполняются.
- `backend/tests/test_b2_*.py`, `b2_drill_store.py`, `scripts/b2_erasure_drill.py`,
  `run_erasure_restore_drill.py`, `deploy/compose.restore-drill.yaml` — изолированные
  проверки. Существующий SSH drill остаётся доступен без нового флага.
- README/AGENTS/DECISIONS/ROADMAP и связанные security/backup/production документы
  указывают B2 как альтернативу обязательному SSH journal, не меняют бизнес-правила.
