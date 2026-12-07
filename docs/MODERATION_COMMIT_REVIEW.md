# Подготовка будущего коммита D80–D83

**Исторический план D83.** Текущая отдельная задача разрешила commit/push релиза
D80–D82 с последним UX поверх опубликованного hotfix1b2855f. Актуальные состав,
ограничения и использованные проверки: [RELEASE_MODERATION_REVIEW.md](RELEASE_MODERATION_REVIEW.md).
Старый список112 и его hashes ниже не подменяют финальное ревью нового состава.

Ветка backend-dev. База: 19fb0f3ba1162d93e680d56817eb4403347d70db.
Индекс не изменяется; commit/push/deploy запрещены текущим заданием.

## Предлагаемый коммит

Название:

```text
feat: unify moderation and complete profile photo correction workflow
```

Описание:

```text
Unify moderation tasks in one globally paginated workspace with protected
participant context, preserved deep links and nested drawer/photo viewer flows.
Restore parent-panel focus when a completed decision removes the modal trigger.

Add independent, versioned moderation measures and profile/photo corrections,
own review requests, scoped notifications and erasure minimization. Protect
self-review, staff targets and the last effective owner. Keep chat history,
quotas, unrelated restrictions and deletion/restore safeguards intact.

Finish voluntary photo verification UX, account-scoped three-day invitation
dismissal, recovery paths and redacted configuration diagnostics. Keep collection
disabled until production consent/version/retention are separately approved.

Include migration 0021, morning digest case snapshots, regression tests,
isolated 0020 backup/restore/upgrade and Linux update-order checks, and release
and manual-acceptance documentation. No production settings or user data.
```

## Точный состав

Замороженный список путей — [moderation-commit-files.txt](moderation-commit-files.txt).
В нём перечисляются только проверенные изменения приложения, миграция 0021,
тесты, инструменты приёмки и документы. Это план состава, не команда staging.
SHA256 файлов на момент подготовки сохраняются в игнорируемом
`.local/webkit-finalization/commit-manifest.json`; при новых правках требуется
повторная проверка, список не следует использовать вслепую.

Всего 112 файлов: 33 backend-кода, миграция0021, 11 backend-тестов,
35 frontend-кода, 13 браузерных тестов/конфигураций, 2 инструмента изолированной
приёмки и 17 документов/инструкций/файл состава. Изменений зависимостей,
production.env, фотографий или ключей в списке нет.

Будущая подготовка индекса после отдельного разрешения: проверить каждый путь
и его diff, затем использовать только явные пути из согласованного списка.
`git add .`, `git add -A`, force push и переписывание истории не допускаются.
На текущем этапе команды добавления, commit и push не выполняются.

Не включать шесть посторонних untracked материалов:

- references/brand/Group 12.png
- references/brand/Group 13.png
- references/brand/Group 15.png
- references/brand/Group 16.png
- references/brand/Group 17.png
- корневой файл `tage 11 and production deployment preparation`

Также не входят .local, отчёты Playwright/trace/снимки, .env/production.env,
личные фотографии, дампы, архивы, резервные копии или ключи. Прежние 22 tracked
references/review не добавляются этим составом, но остаются в истории/дереве Git:
их проверка перед публикацией остаётся отдельным препятствием. Ничего из истории
или пользовательских материалов автоматически не удаляется.

## Проверки и готовность

Подтверждённые причины нестабильности тестов: клик пагинации до загрузки строк
и Escape до завершения busy-состояния/закрытия вложенного окна. Проверки ждут
соответствующие состояния и дополнительно проверяют фокус. Отдельный сценарий
удерживает синтетический ответ сервера: Escape во время отправки не закрывает
окно; после завершения закрытие работает. Полный мобильный прогон выявил реальную
потерю фокуса в Chromium, когда успешное действие удаляет кнопку, открывшую Modal.
В ui.tsx добавлен возврат к заголовку оставшегося родительского dialog, если
исходной кнопки больше нет и фокус не находится в другом открытом dialog.
Таймауты, анимации, стили и бизнес-правила не менялись; sleep/forced clicks
не добавлены.

Два прежних зависания WebKit при ожидании видимости/стабильности элементов
окончательно не объяснены. Успешные повторы не отменяют этого ограничения.
Подробные результаты повторов и недостоверный прогон во время пересборки dist
зафиксированы в MODERATION_ACCEPTANCE.md.

После исправления Modal затронутые сценарии прошли 24/24 на двух мобильных
движках (по три повтора); полный предыдущий мобильный прогон был 48/50 и
сохраняется в отчёте как неуспешный до исправления. Первоначальные зависания
renderer остаются ограничением приёмки.

Связанные production Chromium-регрессии после исправления — 30/30:
admin-drawer, direct-moderation, moderation-workspace, photo-verification,
verification-invitation. Полные результаты и пути артефактов — в отчёте приёмки.

Ruff, TypeScript, ESLint, production build и git diff --check повторены успешно.
Последний аудит рабочих файлов/истории: 543 файла, 1218 объектов, 0 совпадений по шаблонам
секретов. Это не сертификат отсутствия персональных данных. Publication gate
остаётся заблокированным 22 прежними tracked references/review.

Общая серверная приёмка и совместимость0020→0021:
[MODERATION_ACCEPTANCE.md](MODERATION_ACCEPTANCE.md).

Для выпуска нужна миграция0021 до запуска нового API/единственного bot worker.
Новых переменных окружения эти этапы не требуют. Включение сбора фото — отдельное
решение по существующим PHOTO_VERIFICATION_*; в этот коммит реальные значения
не входят. Ручная приёмка: [MODERATION_MANUAL_CHECKLIST.md](MODERATION_MANUAL_CHECKLIST.md).

**Готовность:** состав и локальная проверка подготовлены к ревью. До публикации
остаются отдельная проверка 22 tracked references/review, ручная приёмка настоящего
WebView и два необъяснённых первоначальных WebKit-зависания как явное ограничение.
Фотоверификация на VPS требует отдельного согласования политики и включения.
