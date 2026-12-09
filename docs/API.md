# Локальный API

Базовый путь `/api/v1`. Сервер привязывается к обратной петле и выбирает свободный порт. Адрес и токен передаются оболочке по stdout дочернего процесса. Фронтенд получает токен во фрагменте URL и вычищает фрагмент после чтения. Для API нужен `Authorization: Bearer …`. Ответы JSON. Ошибки содержат `detail`. Сторонние origin отклоняются.

| Метод и путь | Действие |
| --- | --- |
| GET `/health`, `/system/status`, `/system/capabilities` | База, источник тайлов, среда ML, модель, статус токена |
| GET `/places?q=…` | Явный поиск места |
| GET, POST `/areas` | Список и запись территории. Для `radius` передайте `center` и `radius`, для `polygon` — `vertices`. Координаты передаются как долгота, широта |
| GET, DELETE `/areas/{id}` | Чтение и удаление области. Снимки состояния обследований сохраняются |
| POST `/areas/{id}/roads`, GET `/segments?area_id=…` | Загрузка OpenStreetMap и чтение сохранённых сегментов |
| POST `/areas/{id}/roads/import` | Исходный JSON Overpass с `out geom` в теле запроса, до 12 МБ. Сохраняет сегменты внутри территории после полного разбора |
| GET `/segments/{id}`, `/segments/{id}/detections`, `/segments/{id}/history` | Сегмент и связанные результаты |
| POST `/integrations/mapillary/validate`, DELETE `/integrations/mapillary/token` | Проверка и сохранение токена, удаление |
| GET `/mapillary/images?area_id=…`, `/mapillary/coverage?area_id=…` | Съёмка внутри границы, `from` и `to` в формате ISO-даты, до восьми запросов к поставщику и общий лимит 200 записей |
| GET `/mapillary/images/{id}` | Снимок, атрибуция и временный URL превью |
| GET `/models`, `/models/status` | Конфигурация `samdutse.pt` и доступность детектора |
| POST `/uploads` | Тело запроса содержит файл, до 18 МБ. Ответ содержит временный ID |
| GET, POST `/analyses` | История и старт. Для старта передайте `images` со списком объектов `id, name` и при необходимости `area_id` |
| GET `/analyses/{id}`, `/analyses/{id}/summary`, `/analyses/{id}/events` | Текущий этап, статистика и опциональный поток SSE |
| POST `/analyses/{id}/cancel` | Запрос отмены после текущего снимка |
| GET `/previews/{id}` | Локальное превью изображения |
| POST `/detections/{id}/review` | Статус `confirmed`, `false_positive` или `unreviewed` |
| GET `/exports/{id}/csv`, `/exports/{id}/geojson` | Файлы терминального обследования |

JSON ограничен 24 КБ. Ошибки доступа, валидации, поставщика и отмена имеют отдельные статусы.
