#!/usr/bin/env bash
#Запускается с отдельной машины. Сбой сайта или самого наблюдателя прекращает heartbeat.
set -euo pipefail

curl -fsS --max-time 12 https://esstu-gradebook.ru/health | python3 -c '
import json
import sys

try:
    status = json.load(sys.stdin)
except ValueError:
    sys.exit("/health returned invalid JSON")
if not isinstance(status, dict) or status.get("status") != "ok":
    sys.exit("/health is not healthy")
'
#Файл — curl config с HTTPS-адресом приёмника. Секрет не виден в командной строке.
curl -fsS --max-time 12 --proto '=https' --config "${CREDENTIALS_DIRECTORY:?}/heartbeat.curl" >/dev/null
