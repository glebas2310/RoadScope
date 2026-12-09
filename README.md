# RoadScope

Windows-приложение для обследований дорог. Показывает дороги OpenStreetMap и снимки Mapillary, находит выбоины на локальных фотографиях, сохраняет историю и экспортирует CSV и GeoJSON.

## Запуск

Скачайте `RoadScope-Setup-x64.exe`, запустите установщик и откройте RoadScope из меню «Пуск». Интерфейс встроен в окно Tauri 2. Установщик включает автономную установку WebView2, Python, библиотеки инференса и `samdutse.pt`. Сервис запускается при открытии приложения. Для просмотра Mapillary нужен токен в настройках. [Релизы RoadScope](https://github.com/glebas2310/RoadScope/releases)

Данные и журнал запуска `startup.log` находятся в `%LOCALAPPDATA%\RoadScope\data`.

## Детектор

Используется класс **0 — Pothole**. Confidence **0,33**, NMS IoU **0,45**, вход **640 px**. Детектор загружается при первом обследовании. Параметры заданы в [detector.json](backend/app/detector.json).

Выбор устройства автоматический. Установщик с PyTorch CPU работает сразу. Для CUDA можно запустить `RoadScope.exe` с переменной `ROADSCOPE_PYTHON`, указывающей на Python с CUDA-версией PyTorch и зависимостями RoadScope.

Последний сквозной прогон включал 67 снимков, IoU оценки 0,50. Precision 94,29%, Recall 85,71%, F1 89,80%, Score 80,52%.

## Сборка и проверка установщика

Для сборки на Windows x64 нужны CPython, Node.js с npm, Rust MSVC и C++ Build Tools.

```powershell
python -m pip install torch==2.15.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r backend/requirements-ml.txt
python -m scripts.fetch_model
npm install --prefix desktop
.\scripts\build-windows.ps1 -Python (Get-Command python).Source
.\scripts\test-windows.ps1
```

Установщик создаётся в `.work\tauri-release`. Для отладки API можно запустить `.\start.ps1 -Python python` и открыть адрес из вывода вручную. Для повторной проверки детектора на YOLO-выборке запустите `python -m scripts.verify_model test`.

Исходные веса опубликованы Samdutse. Лицензия приложения — AGPL-3.0. [Источник весов](https://huggingface.co/Samdutse/pothole-yolov8) · [LICENSE](LICENSE)
