# Пять категорий и утверждённые обложки

Дополнение после D73. Это обновление справочника и изображений, без изменения
публикации, квот, откликов, мэтчей, модерации или дизайна.

| Название в приложении | Код | Предоставленный оригинал | Рабочая копия |
|---|---|---|---|
| Искусство | art | references/brand/Group 12.png — пара в музее | frontend/public/images/categories/art.webp |
| Кофе и еда | food | references/brand/Group 13.png — бокалы | frontend/public/images/categories/food.webp |
| Прогулки | walks | references/brand/Group 17.png — ангел и Париж | frontend/public/images/categories/walks.webp |
| Впечатления | experiences | references/brand/Group 16.png — кисточки и мастер-класс | frontend/public/images/categories/experiences.webp |
| Спорт | sport | references/brand/Group 15.png — теннисные ракетки | frontend/public/images/categories/sport.webp |

«Еда» в задании соответствует прежней категории «Кофе и еда»: её название и код
не переименованы. Четыре прежних кода/названия/флаги enabled и связи планов
сохраняются. «Все планы» остаётся фильтром, а не строкой справочника.

PNG-оригиналы не изменялись. Рабочие WebP сохраняют встроенные иллюстрации,
цвета и пропорции: максимальная сторона 1440px, quality90; размер всех пяти
около 1МБ вместо 36МБ. Кадрирование и размеры контейнеров остаются прежними.
Существующие изображения приветствия, фона главной, фотографий анкет и отдельного
редакционного контента не подменяются обложками категорий.

## Совместимость

Миграция0019 после0018 обновляет только cover_asset_key четырёх прежних строк
и добавляет sport. Таблицы, идентификаторы и API endpoints не меняются.
Plan/Match получают обложку прежним серверным чтением категории. Frontend
использует общий CATEGORY_CODES/CATEGORY_COVERS; создание, каталог, редактирование,
административные фильтры и редактор поддерживают новый код.

Перед запуском обновлённого интерфейса применить миграцию: старый backend без
sport корректно отклонит неизвестную категорию. Обновление API/frontend/ресурсов
следует выпускать согласованно, без отдельной публикации только миграции.
Автоматическое удаление sport при откате не допускается: на неё могут ссылаться
пользовательские планы. Нужен отдельный совместимый план отката без потери данных.

Windows PowerShell из корня, при остановленных прежних writers:

```powershell
.\backend\.venv\Scripts\python.exe scripts\backup_local.py --writers-stopped
.\backend\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\backend\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini check
```

## Проверки

Добавлены PostgreSQL-проверки пяти категорий: создание, публикация, фильтр,
собственные планы, путь обложки и повторное применение data migration без изменения
опубликованного плана. Браузерные проверки проходят выбор пяти категорий в форме,
сохранение кодов, публикацию, реальные локальные файлы обложек и фильтры на
320/360/390/430/1366/1920px.

Фактические результаты30.11.2026:

- PostgreSQL/head0019:118 passed, без ошибок и пропусков — категории,
  миграция, планы, авторизация, ограничения БД и API
- Chromium production:14 passed; WebKit/Android Chromium:12 passed
- TypeScript, ESLint, Ruff и npm run build прошли
- Alembic check: No new upgrade operations detected
- Локальная миграция после закрытого backup прошла: все12 прежних планов
  побайтово совпали по сериализованным записям до/после; code/title/enabled
  старых категорий не изменены. Всего5 категорий,44таблицы
- API8001 и Vite5173 отвечают200, справочник через proxy содержит5 категорий,
  приватный API без сессии возвращает401, polling/worker heartbeat свежие

Предварительно исправлены импорт общей фикстуры тестовых клиентов и ожидание
загрузки штатно скрытой lazy-фотографии формы на мобильном. Неуспешные прогоны
сохранены отдельно и не засчитаны как успешные. Физический Telegram WebView
этим браузерным прогоном не проверялся.

Основные файлы: frontend/src/data/catalogs.ts, types.ts, pages/CreatePlan.tsx;
пять public/images/categories/*.webp; backend/migrations/versions/0019_category_covers_and_sport.py;
backend/tests/test_categories.py,test_database.py; frontend/tests/plans.spec.ts.
Актуализированы требования, API/схема, решения, roadmap и инструкции запуска.

Скриншот пяти карточек: .local/stage131/screenshots/categories-390.png.
XML-отчёты и подтверждение сохранности локальных записей — только в
.local/stage131; они не включены в Git.

Commit, push и deploy не разрешены этим заданием.
