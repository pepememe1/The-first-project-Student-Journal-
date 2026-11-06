# archive/ — мёртвый код, вынесенный из продукта

Решение Ярослава 30.09.2026: найденный при доводке до «Золота» мёртвый код не удалять, а
«заархивировать в проекте — может в будущем пригодиться». Список из 20 пунктов составлен
инвентаризацией (vulture и поиск вызовов по коду, тестам, вебу и инструментам) и
подтверждён им же; запись — `docs/HISTORY.md`, записи 61–62.

**Ничего отсюда не исполняется, не импортируется и не собирается**: в .exe, сайт и
OTA-бандл каталог не попадает, pytest его не собирает (`pytest.ini: testpaths = tests`),
линтеры его пропускают (`pyproject.toml`: `extend-exclude`, `exclude_dirs`).

| что | откуда |
|---|---|
| `data/`, `schedule/`, `support_kb.py`, `diag_gost.py` | целые модули без единого вызывающего |
| `tools/` | сборщики ассетов и превью, чьи результаты уже лежат в репозитории; дубль упаковщика OTA (`tools/build_ota_bundle.py` — боевой упаковщик `tools/pack_ota_bundle.py`) |
| `fragments/` | функции и константы, вырезанные из ЖИВЫХ модулей; файл `<путь>.txt` повторяет путь модуля, в шапке каждого куска — строки «до переноса» и номер пункта списка |
| `tests/` | тесты вынесенного кода — вместе с ним |
| `sync/sync_engine.py` + 79 тестов в `tests/` | 15.10.2026: старый движок синка, выведенный из цикла 25.09.2026 (его push откатывал правки сайта). Продукт его не импортировал — держал сторож `tests/test_legacy_sync_engine_fenced.py`, — а 79 тестов продолжали его проверять и давали около 10 % клиентского прогона защиты, которой нет. Тесты вынесены поштучно разбором `ast`: живые соседи в тех же файлах остались в `tests/` |

**Ревью 30.10.2026** (решение Ярослава: «неиспользуемое, но потенциально полезное — в
архив»; мёртвый Python с тех пор ловит гейт CI `tools/code_health.py dead`):

| что | откуда |
|---|---|
| `schedule/store.py`, `overrides.py`, `conflicts.py`, `reminders.py` + их тесты в `tests/` | клиентский слой расписания прежнего Qt-экрана: кэш, правки, сверка накладок, задел напоминаний. Вызывающих в продукте не было — программа берёт расписание у локального сервера. Вместе с ними ушла ленивая подгрузка `store` из `schedule/__init__.py` |
| `fragments/app_paths.py.txt`, `estimators.py.txt`, `voice_command.py.txt` (дописан) и `fragments/tests/` | `safe_app_dir`/`safe_app_file` (под удалённый `subjects.json`), `wilson_lower`/`laplace_rate` (частные случаи живых формул), `stt_context` (подсказка Whisper для голосовых команд, так и не подключённая) |

**Доделка 05.11.2026** — то, на чём гейт `dead` оставался красным после 30.10:

| что | откуда |
|---|---|
| `server/app/event_outbox.py` + `tests/test_event_outbox.py`, модель — `fragments/server/app/models.py.txt` | очередь событий (transactional outbox) под несколько процессов сервера — работа 1.1 (`docs/plans/PLAN-MULTIWORKER.md`), сама себя честно называла «НЕ ПОДКЛЮЧЁН». Таблица `event_outbox` на развёрнутых базах остаётся пустой |
| `fragments/server/app/*.py.txt`, `fragments/server/tests/` | `gost.blind_index` (слепой индекс, задел), `vuln_watch.kev_ids`, `alarm.heartbeat` (отметку пишет `record_uptime`), `moderation.on_moderation_message` (прежний хук после commit), `shared_state.degraded` и `window_clear` (признак отдаёт `describe()`), `translate_service.engine_available` (импорт пакета на 252 МБ; доступность решает `status()`) и тесты двух последних |

Сбросы состояния, которые зовут только тесты, не архивируются, а называются `*_for_tests`
(шаблон в `[tool.vulture] ignore_names`): `canary.reset_seen_for_tests`,
`reset_mine_for_tests`, `gif_service.invalidate_categories_cache_for_tests`,
`throttle.gc_now_for_tests`.

**Вернуть** — перенести файл (или кусок из `fragments/`) обратно, вернуть тесты из
`tests/` и прогнать их: за время в архиве код не сопровождался, и окружение вокруг него
могло уйти.

⚠️ `screenshots/` в git не кладётся: на снимках экрана могут быть ПДн.
