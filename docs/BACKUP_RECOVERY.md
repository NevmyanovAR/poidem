# Резервное копирование и восстановление

## Актуально D77 — B2 journal, прежние локальные архивы

Независимый журнал может храниться в Backblaze B2 вместо SSH-приёмника. Полные
age-копии PostgreSQL/разрешённых медиа остаются локальными с ручным скачиванием;
в B2 попадают только минимальные зашифрованные квитанции и подписанная цепочка.
Recovery envelope включает публичные координаты B2/genesis pin и прежние Fernet,
но не Application Key. Ключ B2 получают заново отдельно, age private identity —
только offline. Скачанный журнал не доказательство свежести: при restore требуется
реальная проверка B2 всех версий, восстановление того же ID и прежняя reconciliation.
Обычные14дней не ограничивают хранение journal. SSH-регламент ниже альтернативный.
Реальная приёмка COMPLIANCE ещё не выполнена.
[Пошаговое восстановление и блокеры](BACKBLAZE_JOURNAL_SETUP.md).

## Актуальное дополнение D76 — локальный VPS + Windows

Поддержан локальный full kit прежним scheduler и ручное скачивание
`download-poidem-backup.ps1`. [Точные команды, состав и порядок восстановления](LOCAL_BACKUP_WINDOWS.md).
Независимый journal D75/force ACK/restore gate сохраняются. Постоянный внешний
приёмник журнала нужен даже без off-host ежедневных архивов; выключенный ноутбук
его не заменяет. Production timer и срок/бюджет диска не настроены автоматически.

## Актуально D75 — внешнее хранилище

Текущий head0020/44таблицы. [Полная настройка и точные команды](STAGE13_2.md):
прежний consistent backup/age, restricted append-only SSH, ACK SHA256 до локальной
очистки; root внешнего хоста отдельно очищает daily14дней. Старый произвольный
remote Python/удаление upload-ключом больше не используются. Перед wipe требуется
независимый journal ACK; restore принудительно проверяет текущий набор квитанций.
Ключи запечатываются отдельно age/offline. Настоящие реквизиты не предоставлены,
timer выключен. Описания D73/D72 ниже — история; команды remote очистки D72
не заменяют новый ограниченный приёмник и не должны применяться к нему.

## Актуальное дополнение D73

Актуальный образ приложения использует head0019/44таблицы (D74 добавляет категорию
и обложки без новых таблиц). Снимок и образ
сверяются по сохранённой ревизии; миграции старого снимка проверяются изолированно

Пользователь утвердил14дней обычных копий. Значения LOCAL_RETENTION_DAYS и
REMOTE_RETENTION_DAYS шаблона теперь14; POLICY_APPROVED и timer по-прежнему
не включены автоматически. До реального off-host нельзя объявлять backup готовым.
[Политика удалений и независимого журнала](DATA_ERASURE.md) заменяет прежний
блокирующий B13. Ниже сохранены исторические результаты D72, не повторная проверка.

Новый согласованный snapshot содержит database.dump, media.tar,
erasure-reference.json, SHA256SUMS и прежние метаданные. Карточки удалённых анкет
и проверочные селфи исключены из обычного media allowlist. Сам журнал и ключи
не восстанавливаются из этого snapshot: нужна его актуальная независимая копия.
Отдельный named volume не заменяет внешнее хранение и контроль свежести.

Порядок на **новом изолированном** проекте/пустых volumes:

1. Сверить commit/image/schema с копией и контрольные суммы; остановить writers
2. Подключить актуальный независимый журнал с прежними ключами, проверить его
   продолжение относительно erasure-reference.json; не инициализировать новый
3. Прежний production.sh restore создаёт restore-review-required, восстанавливает
   БД/разрешённые media и выполняет finalize-restore. API/бот остаются остановлены
4. Выполнить reconcile-erasure с reference и явным подтверждением актуальности
   внешнего журнала. Проверяется удаление личных записей/очереди/файлов; создаётся
   отдельное доказательство, связанное с восстановленным nonce. Повтор идемпотентен
5. Выполнить verify-erasure, проверить роли/старые сессии/outbox/целостность файлов
6. Только после отдельной ручной приёмки убрать restore-review-required и явно
   возобновить writers. На любом сбое marker остаётся, запуск не разрешается

Ubuntu, пример **после** восстановления в изолированной среде, не команда для
текущего VPS. Папка копии монтируется только для чтения:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T -v "$PWD/backups/SELECTED:/restore:ro" ops reconcile-erasure --reference /restore/erasure-reference.json --confirm-journal-current
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T ops verify-erasure
```

Копии до0017/без reference не пропускаются через новый автоматический порядок
молча: нужен отдельный drill совместимой миграции/сверки. Не снимать блокировку
просто потому, что pg_restore завершился. Не заменять потерянный ключ/индекс новым.
Внешний журнал должен храниться дольше всех восстанавливаемых копий; точный
дальнейший срок минимальных квитанций и независимая площадка пока не заданы.

Повторяемая локальная проверка только с синтетическими данными:

```powershell
.\backend\.venv\Scripts\python.exe scripts\run_erasure_restore_drill.py --confirm-synthetic-standalone-project
```

Создаёт отдельный Docker-проект без открытых портов. Выводит только булевы
результаты и путь отчёта .local/stage131/drill-*/result.json. Рабочие БД не трогает.

## Историческая подготовка D72

Подготовка для этапа14. На VPS ничего не запускалось. Рабочую БД не использовать
для restore-тестов. Локальные и production Compose не объединять

## Существующая согласованная копия

`deploy/production.sh backup` берёт прежний operation lock, останавливает API и
единственный bot/worker, создаёт PostgreSQL custom dump и разрешённые медиа,
проверяет dump, записывает revision/checksums и COMPLETE. Временные селфи и
проверочные копии исключаются allowlist. БД и медиа соответствуют одному
остановленному состоянию. ENV/ключи сертификата не входят в архив

Обычный backup оставляет writers остановленными для ручной проверки. Новый
`scheduled-backup --confirm-local-bot-stopped` предназначен для планировщика:
требует уже работающие API/бот и approved release, после копии запускает их
обратно. При ошибке копирования также пытается восстановить доступность прежнего
приложения; схема при этой операции не меняется. Если healthcheck запуска не
проходит, ошибка остаётся явной — не выдаётся успешная копия

## Шифрование и off-host

`deploy/scheduled_backup.py` использует этот же backup, затем age и SSH:

1. Проверяет явное утверждение политики, оба срока, public recipient, SSH config
   и отдельный каталог внешнего хоста. Отсутствующие значения — отказ до остановки API
2. Получает согласованную копию и возобновляет приложение до сетевой передачи
3. Шифрует tar публичным age-recipient. Offline private identity на VPS не нужна
4. Передаёт `.upload` по SSH с BatchMode и StrictHostKeyChecking=yes
5. Внешний host проверяет SHA256, атомарно переименовывает файл и лишь после
   успеха применяет утверждённое хранение. Локальная очистка — только своих
   проверенных файлов/каталогов в backups; неизвестные файлы не удаляются

Команды age `-R`, `-o`, `-d -i` сверены с [официальной документацией](https://github.com/FiloSottile/age#usage).
Это CLI-инструмент резервного копирования, не дополнительный сервис приложения

Реальный age+SSH проверен в одноразовом Linux-контейнере: roundtrip, повреждение
шифротекста, проверка суммы, смена host key и удаление старой синтетической копии.
Тестовые сроки2/7дней не утверждают продуктовую политику. Настоящее внешнее
хранилище и его учётная запись пока не предоставлены и не проверены

## Ubuntu VPS — только после разрешения этапа14

1. Выбрать внешний хост вне VPS, срок хранения и ответственного за контроль
2. На отдельной доверенной машине создать offline identity:

```bash
umask 077
age-keygen -o poidem-backup-identity.txt
age-keygen -y poidem-backup-identity.txt > poidem-backup-recipients.txt
```

Identity хранить отдельно от приложения и копий, с контролем доступа. На VPS
переносится только public recipients файл, например `/etc/poidem/backup-recipients.txt`

3. Выделить отдельного SSH-пользователя backup-хоста и приватный каталог700.
   Хосту нужны Python3 и SSH/SFTP. Выдать отдельный ключ передачи с минимальными
   правами; это не GitHub Deploy Key и не ключ расшифрования
4. Создать `/home/deploy/.ssh/backup_config`, mode600, с alias `poidem-backup`,
   HostName, User, IdentityFile, IdentitiesOnly и UserKnownHostsFile. Fingerprint
   сервера сверить независимым каналом; одного ssh-keyscan недостаточно
5. Скопировать backup.env.example и заполнить только утверждённые значения:

```bash
cd /srv/poidem
cp deploy/backup.env.example deploy/backup.env
chmod 600 deploy/backup.env
# Отредактировать без вывода секретов в историю терминала
python3 deploy/scheduled_backup.py --env-file deploy/backup.env --check
```

Файл разбирается прежним безопасным KEY=value parser, shell-код не исполняется.
Рабочий запуск использует EnvironmentFile systemd. В файле нет decryption identity

6. После ручного успешного запуска, проверки off-host суммы и отдельного restore:

```bash
sudo apt-get update
sudo apt-get install age openssh-client
sudo install -m 644 deploy/systemd/poidem-backup.service /etc/systemd/system/
sudo install -m 644 deploy/systemd/poidem-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start poidem-backup.service
sudo journalctl -u poidem-backup.service --since today
# Включать только после проверки результата и утверждённой политики
sudo systemctl enable --now poidem-backup.timer
sudo systemctl list-timers poidem-backup.timer
```

Пути предполагают `/srv/poidem`, как в инструкции основного развёртывания;
если checkout другой, поправить unit.
По умолчанию пример политики выключен и сроки пустые. Расписание в шаблоне —
ежедневно03:30UTC с небольшим jitter. Нужен отдельный контроль ошибки/отсутствия
свежей внешней копии; один timer не доказывает, что копия создана

## Восстановление

1. На доверенной машине расшифровать выбранную внешнюю копию offline identity.
   Проверить checksums, COMPLETE, revision и соответствующий release image
2. Подготовить отдельный Compose project, пустые DB и media volume. Не выполнять
   down -v или restore поверх рабочей среды. Перед рабочим переключением —
   отдельное согласованное окно и сохранённая актуальная копия
3. Выполнить прежний `production.sh restore PATH --confirm-empty-target` только
   на пустой цели с matching revision. Скрипт откажет непустой БД/медиа
4. Finalize отзывает сессии, suppress-ит unfinished outbox, сбрасывает старые
   callback, очищает временные proof-ссылки и завершает pending заявки без материалов
5. API/бот не запускаются. Создаётся `deploy/releases/restore-review-required`;
   официальный start/resume/update откажет до ручной проверки
6. Сверить **удаления после снимка**, роли сотрудников, данные/медиа, историю
   встреч и outbox. Пока независимого журнала удалений нет, это существенный
   блокер автоматического рабочего восстановления и запуска реального пилота
7. Только после подтверждённой сверки и отдельного разрешения оператор снимает
   marker и возобновляет приложение. Не удалять marker ради обхода проверки

Новая анкета после обычного удаления не восстанавливается. Но восстановление
старого backup — отдельный случай: без более свежего журнала удалений нельзя
обещать, что удалённые после снимка данные не вернутся. Поэтому автоматический
запуск восстановленного снимка запрещён

## Windows PowerShell — воспроизводимый изолированный drill

Запуск из корня. Используются только синтетические данные. Нужны Docker Desktop
и установленное backend .venv. Не использовать рабочий .env вместо drill.env

```powershell
$drillRoot = Join-Path (Get-Location) '.local\stage13\manual-drill'
New-Item -ItemType Directory -Force (Join-Path $drillRoot 'restore') | Out-Null
# Только новые синтетические секреты; существующий drill.env не перезаписывается
@'
from pathlib import Path
import secrets
import sys
root = Path(sys.argv[1]).resolve()
values = {name: secrets.token_hex(24) for name in (
    "DRILL_ADMIN_PASSWORD", "DRILL_APP_PASSWORD", "DRILL_MIGRATION_PASSWORD"
)}
values["DRILL_PROOF_DIRECTORY"] = (root / "restore").as_posix()
with (root / "drill.env").open("x", encoding="utf-8", newline="\n") as output:
    output.write("".join(f"{key}={value}\n" for key, value in values.items()))
'@ | .\backend\.venv\Scripts\python.exe - $drillRoot
if ($LASTEXITCODE -ne 0) { throw 'drill.env не создан; проверьте выбранный новый каталог' }
$drillProject = 'poidem-stage13-drill-manual'
$drillCompose = @('--project-name', $drillProject, '--env-file', "$drillRoot\drill.env", '-f', 'deploy/compose.restore-drill.yaml')
docker compose @drillCompose config --quiet
docker compose @drillCompose build ops
docker compose @drillCompose up -d --wait db
docker compose @drillCompose run --rm --no-deps ops python -m alembic -c backend/alembic.ini upgrade head
docker compose @drillCompose up -d --wait api
docker compose @drillCompose run --rm --no-deps ops
.\backend\.venv\Scripts\python.exe scripts\run_restore_drill.py --confirm-synthetic-standalone-project --project $drillProject --run-directory $drillRoot
```

`run_restore_drill.py` использует бинарные Python streams, не PowerShell5 `>` для
dump/tar. Существующую целевую БД не перезаписывает. Отчёты baseline/performance/
restore-result находятся в выбранной игнорируемой папке; целевой API/бот не стартуют.
Повтор с чистой целью — новый явно именованный test-project, не очистка основной БД
