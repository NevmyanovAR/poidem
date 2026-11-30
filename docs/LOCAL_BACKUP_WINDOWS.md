# Ночные копии на VPS и скачивание на Windows

Этот регламент дополняет D75/D77, не заменяет независимый журнал удалений.
Актуальное подключение без второго VPS — [Backblaze B2](BACKBLAZE_JOURNAL_SETUP.md).
SSH ниже остаётся совместимой альтернативой; DB/media-копии остаются локальными.
Никаких подключений к настоящему VPS, включения timer или изменений сервера
в рамках подготовки не выполняется. Схема БД остаётся0020/44таблицы.

## Границы готовности

Обычные архивы можно хранить локально на основном VPS и вручную скачивать
на ноутбук. Они зашифрованы age. **Закрытый age identity хранится только у оператора,
вне VPS**, с отдельной защищённой копией; SSH-ключ входа на VPS — другой ключ.

При потере диска VPS доступен снимок последнего успешного скачивания, а не все
последующие изменения. Частоту ручного скачивания оператор выбирает с учётом
допустимой потери новых данных. Независимый журнал при этом защищает от возвращения
аккаунтов, удалённых уже после старого снимка.

Периодически выключенный ноутбук не подтверждает удаления в момент их исполнения.
Поэтому production блокируется без проверенного независимого актуального журнала.
В D77 выбран Backblaze B2 с COMPLIANCE и полной проверкой версий; второй VPS
не требуется. Альтернатива — SSH-приёмник с фиксированным journal_id и монотонным
head из [D75](STAGE13_2.md). Сам ноутбук не заменяет ни один вариант.
Переносить туда ежедневные DB/media архивы необязательно для этой схемы.
Нельзя включать SSH ERASURE_JOURNAL_EXTERNAL_READY без настоящей проверки,
подменять ACK локальным файлом, инициализировать новый journal после потери
или обходить restore gate. Если независимый хост недоступен, удаление не завершается,
а full backup не объявляется готовым.

## Состав и порядок

Тот же `deploy/scheduled_backup.py`, тот же systemd timer и operation lock,
новая настройка `BACKUP_DESTINATION=local`. Режим SSH D75 сохранён.

1. Проверяются public age recipients, конфигурация, размеры DB/разрешённых media/
   журнала и свободное место. Нехватка места отклоняет операцию до остановки.
2. Прежний production.sh останавливает API/единственный бот, делает согласованный
   dump и media allowlist, reference и экспорт encrypted journal с принудительным
   независимым ACK. Временные селфи/закрытые карточки удалённых анкет не копируются.
3. На успехе и ошибке прежнее приложение возобновляется; время от начала stop
   до завершения resume выводится как `Backup downtime seconds`. Если возобновление
   не удалось, операция завершается ошибкой. Durable marker + ExecStopPost
   повторяют восстановление доступности после остановки задания; restore gate
   проверяется и при этом. Это не оживляет намеренно остановленное приложение.
4. Внешний tar поток сразу поступает в age, без второй незашифрованной tar-копии.
   Промежуточные dump/media лежат в закрытом0700 workspace и удаляются после попытки,
   включая обычные ошибки. После аварийного отключения питания могут остаться
   незавершённые workspace/partial — проверить перед ручной очисткой.
5. Только после успешного age появляются `.tar.age`, SHA256 и финальный JSON receipt.
   Незавершённые `.partial` не предлагаются для скачивания. Размер файла ограничен
   доступным бюджетом ОС; запас места повторно проверяется перед шифрованием.
6. После новой успешной копии удаляются только известные завершённые устаревшие
   локальные архивы; самая новая копия сохраняется. Старые успешные копии не удаляются
   ради начала операции, если новой копии пока нет.

Внутри шифрования:

- прежний snapshot: database.dump, media.tar, erasure-reference.json, SHA256SUMS,
  schema/checkout/image metadata и COMPLETE;
- `recovery/journal.tar`: encrypted anchor/receipts, состояние на момент снимка;
- `recovery/production.env`: необходимые секреты приложения и стабильные Fernet
  ключи журнала/закрытых карточек, только внутри age;
- compose, backup.env и Nginx template;
- `bundle-manifest.json`: размеры/SHA256 всех членов, проверяемые до распаковки.

Обычный SSH-режим D75 не получил env/ключи задним числом; full kit — отдельный
формат `poidem-full-v1` локального назначения. Age identity, приватные SSH-ключи,
TLS private key и произвольные файлы VPS не включаются. Сертификат можно получить
повторно; новые SSH-ключи после утраты VPS согласуются отдельно. Нужен проверенный
checkout/image той же версии: исходники и Docker registry сами по себе не backup.

## Ubuntu: сначала измерения, затем выбор хранения

Команды ниже — для будущего разрешённого запуска оператором на VPS, здесь не исполнялись.
Домен/production.env/сборка/migrations/независимый journal должны быть подготовлены
по [PRODUCTION_DEPLOYMENT.md](PRODUCTION_DEPLOYMENT.md) и D75. API и один бот уже работают.

```bash
cd /srv/poidem
sudo apt-get install -y age openssh-client
cp deploy/backup.local.env.example deploy/backup.env
chmod 600 deploy/backup.env
```

На offline машине создать `age-keygen -o recovery-identity.txt`, сохранить identity
и его защищённую независимую копию. На VPS передать **только** public output
`age-keygen -y recovery-identity.txt`, например `/etc/poidem/backup-recipients.txt`.
В backup.env задать его абсолютный путь. Не помещать private identity в production.env.

Измерение не останавливает сервисы и не создаёт архив:

```bash
python3 deploy/scheduled_backup.py --env-file /srv/poidem/deploy/backup.env --measure
df -h /srv/poidem/backups
```

Поля JSON: database_bytes, media_bytes, journal_bytes, disk_total_bytes,
disk_free_bytes, encrypted_archives_bytes и latest_archive_bytes (null до первой копии).
Они не содержат имён пользователей, фото или секретов.

Пробная копия без включения расписания и без автоматической ротации:

```bash
python3 deploy/scheduled_backup.py --env-file /srv/poidem/deploy/backup.env --trial
python3 deploy/scheduled_backup.py --env-file /srv/poidem/deploy/backup.env --measure
```

Сохранить receipt с фактическими `size`, `downtime_seconds`, `elapsed_seconds`
и свободным местом. Здесь размер/свободное место/простой настоящего VPS **не измерены**.
Не переносить размеры синтетических тестов на реальные данные.

Срок для основного диска в шаблоне пустой. После измерений выбрать **1–14 дней**,
не превышая ранее утверждённые14дней. Короткий локальный срок не удаляет скачанные
копии автоматически; оператор также соблюдает14-дневную политику обычных копий
на ноутбуке. При необходимости другого срока сначала согласовать его.

Бюджет BACKUP_MAX_BYTES в байтах выделяется **только для накопленных шифрованных
архивов**. Планировать как минимум `(дней хранения + 2) × размер полной копии`
с запасом роста; это оценка, не автоматическое утверждение. Дополнительно нужны
временный workspace и резерв `max(BACKUP_MIN_FREE_BYTES, 10% раздела)`.
Проверка начала использует консервативную оценку `3 × (DB + media + journal) +64MiB`.
Если данных/места мало, сократить локальный срок либо добавить диск, а не убирать
проверку пространства. Ротация выполняется после новой успешной копии.

Защищённым редактором заполнить backup.env:

```dotenv
BACKUP_DESTINATION=local
BACKUP_POLICY_APPROVED=true
BACKUP_RECIPIENTS_FILE=/etc/poidem/backup-recipients.txt
BACKUP_LOCAL_RETENTION_DAYS=ЧИСЛО_ПОСЛЕ_ИЗМЕРЕНИЙ
BACKUP_MAX_BYTES=БЮДЖЕТ_ПОСЛЕ_ИЗМЕРЕНИЙ
BACKUP_MIN_FREE_BYTES=2147483648
```

До корректных чисел выполнение отклоняется. Проверить обычный запуск и скачать
архив, выполнить изолированное восстановление, только затем разрешается timer:

```bash
python3 deploy/scheduled_backup.py --env-file /srv/poidem/deploy/backup.env --check
python3 deploy/scheduled_backup.py --env-file /srv/poidem/deploy/backup.env
bash deploy/production.sh status
sudo install -m 644 deploy/systemd/poidem-backup.service deploy/systemd/poidem-backup.timer deploy/systemd/poidem-backup-alert.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now poidem-backup.timer
systemctl list-timers poidem-backup.timer
```

Прежний timer:03:30UTC ежедневно, до15минут jitter.
Это06:30Europe/Moscow; при необходимости ночи именно по московскому времени
оператор до включения выбирает `OnCalendar=*-*-* 03:30:00 Europe/Moscow`
в существующем timer. Здесь расписание на VPS не изменено.
Ручной запуск и timer сериализованы backup.lock;
операции развёртывания — прежним operation.lock.
Никакого cron/второго scheduler не добавлено.

При ошибке проверить статус/код завершения и общий owner alert из D75.
Логи смотреть оператору осторожно, не пересылать env/config/inspect целиком:

```bash
systemctl status poidem-backup.service
journalctl -u poidem-backup.service -u poidem-backup-alert.service --since today
bash deploy/production.sh status
bash deploy/production.sh backup-recover
```

Если исчез VPS или его сеть, его же Telegram worker не гарантирует сигнал:
независимый контроль доступности и свежести копий остаётся необходимым.

## Windows PowerShell: скачать полную зашифрованную копию

Требуется OpenSSH Client (`ssh.exe`, `scp.exe`). Используется существующий ключ
входа deploy, **не age identity**. Проверить fingerprint VPS по независимому каналу
и заранее сохранить host key в known_hosts. Скрипт всегда StrictHostKeyChecking=yes,
BatchMode=yes, IdentitiesOnly=yes, без запроса пароля/автоматического доверия ключу.

Из корня checkout:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\download-poidem-backup.ps1 -Server deploy@212.69.85.148 -IdentityFile "$env:USERPROFILE\.ssh\ВАШ_СУЩЕСТВУЮЩИЙ_КЛЮЧ" -Destination "$env:USERPROFILE\PoidemBackups"
```

Не выполнялось против этого IP в рамках разработки. Не указывать private key
в тексте команды: передаётся только путь к существующему файлу. SSH alias из
своего config также допускается; -Port и -KnownHostsFile необязательны.

Если SSH-ключ защищён фразой, заранее добавить его через `ssh-add` в настроенный
ssh-agent. Скрипт не запрашивает и не сохраняет парольную фразу.

Для **необязательного -CreateNew** установить service/alert unit и выполнить
daemon-reload командами выше, но **не включать timer** до приёмки restore.
Через `sudo visudo -f /etc/sudoers.d/poidem-backup-download` оператор может разрешить
только запуск прежнего задания:

```sudoers
deploy ALL=(root) NOPASSWD: /usr/bin/systemctl start poidem-backup.service
```

Проверить `sudo visudo -cf /etc/sudoers.d/poidem-backup-download`, права0440.
Обычное скачивание без -CreateNew этого разрешения не требует. Не разрешать
произвольный systemctl/shell. Unit и его пути должны принадлежать root, а
WorkingDirectory соответствовать RemoteDirectory.

Создать новую копию тем же настроенным механизмом и скачать её:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\download-poidem-backup.ps1 -Server deploy@212.69.85.148 -IdentityFile "$env:USERPROFILE\.ssh\ВАШ_СУЩЕСТВУЮЩИЙ_КЛЮЧ" -Destination "$env:USERPROFILE\PoidemBackups" -CreateNew
```

Без -CreateNew скачивается последняя завершённая полная копия. С -CreateNew
запускается **прежний systemd service**, а не дочерний backup внутри SSH-сессии:
разрыв подключения не отменяет задание. `systemctl start` ждёт его завершения;
ошибка создания не подменяется скачиванием старой копии. Получение descriptor
сверяет серверную сумму, SCP передаёт только `.age`, Windows повторно проверяет
длину/SHA256. Файл сначала `.partial`, затем атомарное переименование. Папка:
`PoidemBackups\UTC-дата_время_ID\archive.tar.age` + download-receipt.json.

Повторное скачивание того же файла сверяет его и сохраняет без изменений.
Другой/повреждённый файл не перезаписывается; старые папки не удаляются.
При обычном обрыве собственный partial удаляется, предыдущие копии сохраняются.
Не расшифровывать в Git/общедоступной папке; защитить диск ноутбука и доступ к identity.

## Полное восстановление

Проверка SHA скачивания не является проверкой восстановления. Использовать новый
изолированный VPS/Compose project/пустые DB и media, совпадающий checkout/image/head.
Не восстанавливать поверх рабочей БД. Сначала на защищённой машине оператора:

```bash
umask 077
age -d -i /secure/recovery-identity.txt -o /secure/kit.tar /secure/SELECTED.tar.age
python3 deploy/restore_bundle.py --archive /secure/kit.tar --destination /secure/poidem-recovery
```

PowerShell для расшифровки (если age уже установлен):

```powershell
age.exe -d -i 'D:\Secure\recovery-identity.txt' -o 'D:\Secure\kit.tar' 'D:\PoidemBackups\ДАТА\SELECTED.tar.age'
if ($LASTEXITCODE -ne 0) { throw 'Расшифровка не завершена' }
python .\deploy\restore_bundle.py --archive 'D:\Secure\kit.tar' --destination 'D:\Secure\poidem-recovery'
```

Не использовать `>` в Windows PowerShell5 для бинарного вывода. Manifest проверяется
до извлечения; ссылки, traversal, дубли, повреждения и неполный набор отклоняются.
Конфигурации и stable Fernet из recovery/production.env восстанавливает оператор
защищённым редактором, **не source**, с новым project/domain/паролями/SSH по ситуации.
Стабильные Fernet нельзя заменять случайными, иначе journal/карточки не прочитать.

Журнал в комплекте актуален **на момент снимка**. С тех пор могли удалиться другие
аккаунты. Для B2 до запуска выполнить restore-b2-journal/verify по
[D77](BACKBLAZE_JOURNAL_SETUP.md), затем прежнюю сверку относительно reference.
Для альтернативного SSH-пути получить текущий head/журнал независимого хоста
операторским доступом: upload key не выдаёт произвольное чтение.
При утрате последнего journal или его ключей остановиться, а не инициализировать новый.

Дальше [BACKUP_RECOVERY.md](BACKUP_RECOVERY.md) и [D75](STAGE13_2.md):

1. Подключить **актуальный** независимый erasure-journal и прежние ключи к новому
   изолированному Compose. Проверить forced remote freshness, не менять readiness
   флаги ради запуска. Материалы `.anchor`/UUID.receipt из старого kit — только
   исходный снимок, а не доказательство актуальности.
2. Поднять только DB. `production.sh restore` с папкой snapshot из kit создаёт
   restore-review-required, восстанавливает PostgreSQL и прежний media allowlist,
   отзывает старые сессии/callback и подавляет старый unfinished outbox.
3. Выполнить reconcile-erasure с reference из snapshot и явным подтверждением
   актуального **внешнего** journal. Force ACK отклоняет откат набора квитанций.
4. Проверить удалённый аккаунт, файлы и историю второго участника, роли, media hashes,
   выполнить verify-erasure и ручную приёмку marker. API/бот пока остановлены.
5. Только после отдельного разрешения возобновить один API/бот, переиздать TLS при
   необходимости и проверить Telegram с двумя тестовыми аккаунтами.

Пример импорта **только что полученного и проверенного по внешнему head** journal
в новый пустой volume. Это Ubuntu/Bash, не Windows-редирект. `production.env`
уже содержит прежние Fernet и настоящую SSH-конфигурацию независимого журнала:

```bash
docker compose --env-file deploy/production.env -f compose.production.yaml run --rm --no-deps -T --entrypoint python ops -c '
import io, os, re, sys, tarfile
from pathlib import Path
from poidem.settings import load_settings
from poidem.services import erasure_journal as journal, journal_remote
try:
    settings = load_settings()
    root, cipher = journal.configured(settings)
    assert root.is_dir() and not any(root.iterdir())
    root.chmod(0o700)
    os.umask(0o077)
    raw = sys.stdin.buffer.read(64 * 1024 * 1024 + 1)
    assert len(raw) <= 64 * 1024 * 1024
    with tarfile.open(fileobj=io.BytesIO(raw)) as source:
        rows = source.getmembers()
        names = [r.name for r in rows]
        assert len(rows) <= 4096 and len(set(names)) == len(names) and ".anchor" in names
        assert all(r.isfile() and (r.name == ".anchor" or re.fullmatch(r"[a-f0-9-]{36}\.receipt", r.name)) for r in rows)
        for row in rows:
            with source.extractfile(row) as src, (root / row.name).open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
    journal.read(settings)
    journal_remote.mirror(settings, force=True)
    print("Journal imported and independently confirmed; restore gate unchanged")
except Exception:
    raise SystemExit("Journal import refused; do not start API or bot") from None
' < /secure/CURRENT-JOURNAL.tar
```

UID10001 должен владеть volume. Права0700 обязательны: импорт файлов в каталог0755
справедливо отклоняется прежним journal lock. Команда не создаёт новый journal_id,
не меняет readiness, не запускает API/бота; более старый набор квитанций не получит
remote ACK. При ошибке не стирать/заменять файлы вслепую — проверить источник/ключи
и повторять процедуру только на новом пустом volume.

Даже расшифрованный старый kit сам по себе не разрешает запуск. Если notebook был
выключен во время следующих удалений, единственный источник свежести — независимый
journal, а не дата последнего скачивания.

## Что оператор делает самостоятельно

1. Подготавливает независимый постоянно доступный journal и проверяет настоящий ACK.
2. Хранит offline age identity и его отдельную защищённую копию.
3. Измеряет фактическую пробную копию/свободное место/простой на VPS; выбирает срок
   и бюджет, заполняет backup.env. Здесь срок/бюджет для реального VPS не выбраны.
4. Скачивает комплект, проверяет restore в изоляции и только затем включает timer.
5. Периодически скачивает копии, проверяет восстановление и соблюдает14-дневную
   политику обычных копий. Ноутбук не является непрерывным независимым журналом.

## Выполненные проверки

Проверено на изолированных синтетических данных:

- Целевые pytest на Windows/PostgreSQL: **78 passed**, без пропусков. Размеры,
  резерв места/бюджет, ротация, комплект и пути/суммы, public key, cleanup после
  сбоя age, неполные receipt, systemd start без fallback, прежний SSH и erasure gate.
- **3 passed** в Linux: реальный Bash production.sh с подменёнными командами Docker,
  отказ dump → resume, отсутствие оживления намеренно остановленного приложения,
  запрет recovery при restore-review-required. Это проверка командной логики,
  не замер настоящего production-простоя.
- Реальные Windows PowerShell5/OpenSSH/SCP с изолированным loopback SSH-сервером:
  скачивание/размер/SHA, повтор без изменения предыдущего файла, -CreateNew,
  отсутствующий SSH key, чужой host key, закрытие SFTP и изменённые переданные байты.
  В контейнере запуск unit/Docker моделировался; настоящий systemd на VPS не запускался.
- Реальный age с ограничением RLIMIT_FSIZE: слишком большой ciphertext отклонён,
  partial убран, успешные копии не тронуты. Отсутствующий offline identity
  и повреждённый age-файл также не дали успешного восстановления.
- **Именно скачанный Windows комплект** расшифрован и восстановлен через pg_restore
  в новом Docker-проекте без открытых портов. PostgreSQL и фото совпали с исходными;
  применена сверка удалений, старый аккаунт не вернулся, peer profile/история сохранены,
  свежая регистрация работает, startup gate проверен. API/бот не запускались.
- Ruff и git diff --check прошли. Frontend не изменён, его проверки не запускались.
  Рабочие локальные API/Vite/proxy отвечают200, приватный API без сессии401,
  один bot polling/worker имеет свежие heartbeat. Миграций в этой доработке нет.

Доказательства в игнорируемой `.local/local-backup/`: `final-tests.xml`,
`ssh-tests.json`, `decrypt-result.json`, `downloaded-restore-result.json`,
`restored-proof/`. Входные PostgreSQL/media получены новым реальным изолированным
drill `.local/stage131/drill-202611301759126309/`. Не публиковать эти private fixtures,
тестовые ключи и восстановленные файлы.

Реального VPS, его диска, production timer, внешнего ACK и доставки owner alert
эти проверки не подтверждают. Размер/срок/бюджет VPS остаются шагом оператора.
