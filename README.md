# RoadScope

Windows-приложение для обследований дорог. Показывает дороги OpenStreetMap и снимки Mapillary, находит выбоины на локальных фотографиях, сохраняет историю и экспортирует CSV и GeoJSON.

## Запуск

Скачайте `RoadScope-Setup-x64.exe`, запустите установщик и откройте RoadScope из меню «Пуск». В комплект входят Python, библиотеки инференса и `samdutse.pt`. Окно приложения использует Microsoft Edge. Для просмотра Mapillary нужен токен в настройках. [Релизы RoadScope](https://github.com/glebas2310/RoadScope/releases)

## Детектор

Используется класс **0 — Pothole**. Confidence **0,33**, NMS IoU **0,45**, вход **640 px**. Детектор загружается при первом обследовании. Параметры заданы в [detector.json](backend/app/detector.json).

Выбор устройства автоматический. Установщик с PyTorch CPU работает сразу. Для CUDA можно запустить `RoadScope.exe` с переменной `ROADSCOPE_PYTHON`, указывающей на Python с CUDA-версией PyTorch и зависимостями RoadScope.

Последний сквозной прогон включал 67 снимков, IoU оценки 0,50. Precision 94,29%, Recall 85,71%, F1 89,80%, Score 80,52%.

## Запуск из исходников

```powershell
python -m pip install -r backend/requirements-ml.txt
python -m scripts.fetch_model
.\start.ps1 -Python python
```

Загрузчик сверяет SHA-256 с исходным файлом. Сборка установщика выполняется через `.\scripts\build-standalone.ps1 -Python <путь-к-Python>`. Для повторной проверки на YOLO-выборке запустите `python -m scripts.verify_model test`.

Исходные веса опубликованы Samdutse. Лицензия приложения — AGPL-3.0. [Источник весов](https://huggingface.co/Samdutse/pothole-yolov8) · [LICENSE](LICENSE)
