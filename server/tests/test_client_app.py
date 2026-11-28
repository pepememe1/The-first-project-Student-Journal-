"""Версия приложения в сессиях и обязательное обновление отставших на пять выпусков.

Отставание считается только до выложенной сборки: `.exe` собирается не на каждый выпуск,
и счёт по всему `desktop_update.RELEASES` однажды заблокировал бы каждого, у кого стоит
последняя доступная программа (на бою 4.1.4 при списке до 4.1.6, ревью 10.11.2026).
"""
import builtins
import io
import json
import os
import pathlib
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

import desktop_update
from app import client_app
from app.main import app
from app.routers import appupdate, desktopupdate

from conftest import fresh_app_state, make_admin

MAX = desktop_update.MAX_RELEASES_BEHIND
PAGE = "/web/student/home"


@pytest.fixture(autouse=True)
def _nothing_published(tmp_path, monkeypatch):
    """Каталоги манифестов — пустые временные, и до первого чтения сервер ничего не знает.

    Автофикстура встаёт раньше `client`, поэтому старт службы в нём читает именно эти
    каталоги, а не `server/ota_bundles` машины, на которой идёт прогон."""
    monkeypatch.setattr(desktopupdate, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(appupdate, "OTA_DIR", tmp_path / "ota")
    client_app.reset()
    yield
    client_app.reset()


def _publish_exe(version):
    d = os.path.join(desktopupdate.DOWNLOADS_DIR, desktop_update.UPDATES_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, desktop_update.MANIFEST_NAME), "w", encoding="utf-8") as fh:
        json.dump({"version": version, "full": {"file": "GradeBookAI.exe"}}, fh)
    pathlib.Path(d, "GradeBookAI.exe").touch()


def _publish_bundle(**fields):
    appupdate.OTA_DIR.mkdir(parents=True, exist_ok=True)
    data = {"version": "1.261110.1200", "file": "1.261110.1200.zip", "checksum": "a" * 64}
    data.update(fields)
    (appupdate.OTA_DIR / "latest.json").write_text(json.dumps(data), encoding="utf-8")
    with ZipFile(appupdate.OTA_DIR / data["file"], "w") as zip_file:
        zip_file.writestr("index.html", "<!doctype html>")


def test_the_release_list_ends_with_the_current_version():
    #Забытая строка в RELEASES означала бы: новый выпуск вышел, а счёт отставания стоит.
    assert desktop_update.RELEASES[-1] == desktop_update.release_number()
    keys = [desktop_update.parse_version(r) for r in desktop_update.RELEASES]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)


def test_nobody_on_the_latest_available_build_is_ever_stopped(monkeypatch):
    """Свойство: кто стоит на выложенной сборке или новее, того не блокируют, сколько бы
    выпусков без сборки ни вышло после неё. Перебираются все выпуски списка как
    «выложенный», обе платформы и любая версия у человека от выложенной и выше."""
    future = tuple("4.%d" % n for n in range(2, 2 + 2 * MAX))
    monkeypatch.setattr(desktop_update, "RELEASES", desktop_update.RELEASES + future)
    releases = desktop_update.RELEASES
    for platform in client_app.BLOCKED_PLATFORMS:
        for i, top in enumerate(releases):
            client_app.note_available(platform, top)
            for mine in releases[i:]:
                header = "%s/%s+1" % (platform, mine)
                assert client_app.update_required(header, PAGE) == 0, (platform, top, mine)
    #Сценарий не пустой: по всему списку человек на 4.1.6 отстал бы на 2·MAX выпусков, и
    #прежний счёт его заблокировал бы. Без этой строки свойство выполнялось бы и у
    #продукта, который не блокирует никого.
    assert desktop_update.releases_behind("4.1.6") >= MAX


def test_far_behind_the_published_build_is_still_stopped():
    #Обратная сторона свойства: блокировка не выключена, она считает до выложенной сборки.
    client_app.note_available("exe", "4.1.4")
    assert client_app.update_required("exe/3.9.9", PAGE) == 6
    assert client_app.update_required("exe/4.0", "/sync/pull") == MAX
    #4.1 отстаёт от 4.1.4 на четыре выпуска; 4.1.5 и 4.1.6 без сборки в счёт не идут.
    assert client_app.update_required("exe/4.1", PAGE) == 0
    assert desktop_update.releases_behind("4.1") >= MAX, "без границы его бы заблокировали"


def test_unknown_availability_stops_nobody():
    #Не знаем, до чего можно обновиться, — не блокируем: человек без журнала хуже
    #человека на старой сборке.
    assert client_app.update_required("apk/3.0", PAGE) == 0
    assert client_app.update_required("exe/3.0", PAGE) == 0
    for junk in ("", None, "лишнее", {"v": 1}, ["4.1.4"], 7):
        client_app.note_available("exe", junk)
        assert client_app.available("exe") == ""
        assert client_app.update_required("exe/3.0", PAGE) == 0


def test_only_apps_are_stopped_and_update_paths_stay_open():
    for platform in client_app.BLOCKED_PLATFORMS:
        client_app.note_available(platform, desktop_update.release_number())
    old = "apk/3.0"
    assert client_app.update_required(old, PAGE) >= MAX
    #Сайт, свежая сборка, мусор и сборки без заголовка не блокируются никогда.
    assert client_app.update_required("web/3.0", PAGE) == 0
    assert client_app.update_required("apk/" + desktop_update.release_number(), "/web/x") == 0
    assert client_app.update_required("apk/лишнее", "/web/x") == 0
    assert client_app.update_required(None, "/web/x") == 0
    #Без этих адресов обновиться было бы нечем.
    for path in ("/app/updates", "/app/bundles/1.2.3.zip", "/desktop/updates", "/health"):
        assert client_app.update_required(old, path) == 0, path


def test_the_check_on_each_request_touches_no_disk(monkeypatch):
    """Ядро у сервера одно (§4.42): проверка стоит на каждом запросе и читает только
    память. Обратный ход: проверка, читающая манифест, упрётся в запрет открытия файла."""
    client_app.note_available("exe", "4.1.4")
    client_app.note_available("apk", "4.1.6")
    touched = []

    def no_disk(*args, **kwargs):
        touched.append(str(args[:1]))
        raise OSError("диск запрещён")

    #Запрет снимается до проверок: отчёт pytest о падении сам читает файлы с диска.
    with monkeypatch.context() as mp:
        for target, name in ((builtins, "open"), (io, "open"), (os, "stat"),
                             (os.path, "isfile"), (pathlib.Path, "read_text"),
                             (pathlib.Path, "is_file")):
            mp.setattr(target, name, no_disk)
        try:
            got = [client_app.update_required(h, PAGE)
                   for h in ("exe/3.9.9", "apk/4.1.6", "apk/3.0+1")]
        except OSError as e:
            got = [repr(e)]
    assert not touched, "проверка обновления полезла на диск: %s" % touched
    assert got[0] > 0 and got[1] == 0 and got[2] > 0, got


def test_a_stale_app_gets_426_with_a_machine_readable_reason(client):
    client_app.note_available("apk", desktop_update.release_number())
    r = client.get(PAGE, headers={"X-Gb-App": "apk/3.0+123"})
    assert r.status_code == 426 and r.headers.get("x-gb-reason") == "update_required"
    assert r.json()["update_required"] is True
    #Обратный ход: та же просьба от свежей сборки до проверки не доходит.
    fresh = client.get("/health", headers={"X-Gb-App": "apk/3.0"})
    assert fresh.status_code == 200


def test_desktop_manifest_handler_moves_the_bound(client):
    """Выкладка `.exe` доходит до счёта с первой же проверкой обновлений, без рестарта."""
    assert client.get(PAGE, headers={"X-Gb-App": "exe/4.0"}).status_code != 426
    _publish_exe("4.1.4")
    assert client.get("/desktop/updates").json()["version"] == "4.1.4"
    assert client_app.available("exe") == "4.1.4"
    assert client.get(PAGE, headers={"X-Gb-App": "exe/4.0"}).status_code == 426
    assert client.get(PAGE, headers={"X-Gb-App": "exe/4.1"}).status_code != 426


def test_bundle_manifest_handler_moves_the_bound_and_keeps_the_field_inside(client):
    _publish_bundle(release="4.1.6")
    body = client.get("/app/updates").json()
    assert body["version"] == "1.261110.1200"
    assert "release" not in body, "выпуск веб-слоя — для сервера, телефону он не нужен"
    assert client_app.available("apk") == "4.1.6"
    assert client.get(PAGE, headers={"X-Gb-App": "apk/4.0"}).status_code == 426


def test_bundle_without_release_leaves_phones_unblocked(client):
    #Манифест бандлов до 10.11.2026 выпуска не называет: не знаем — не блокируем.
    _publish_bundle()
    client.get("/app/updates")
    assert client_app.available("apk") == ""
    assert client.get(PAGE, headers={"X-Gb-App": "apk/3.0"}).status_code != 426


def test_manifest_without_actual_artifact_does_not_lock_out_users(client):
    _publish_exe("4.1.6")
    _publish_bundle(release="4.1.6")
    pathlib.Path(desktopupdate.DOWNLOADS_DIR, desktop_update.UPDATES_DIR_NAME,
                 "GradeBookAI.exe").unlink()
    (appupdate.OTA_DIR / "1.261110.1200.zip").unlink()
    client.get("/desktop/updates")
    client.get("/app/updates")
    for platform in ("exe", "apk"):
        assert client.get(PAGE, headers={"X-Gb-App": f"{platform}/4.0"}).status_code != 426


def test_server_start_reads_both_manifests():
    """Запуск службы читает манифесты сам: до первой проверки обновлений сервер уже
    знает выложенные сборки. Обратный ход: убрать вызовы из `lifespan` — краснеет."""
    _publish_exe("4.1.4")
    _publish_bundle(release="4.1.5")
    fresh_app_state()
    with TestClient(app) as c:
        assert client_app.available("exe") == "4.1.4"
        assert client_app.available("apk") == "4.1.5"
        assert c.get(PAGE, headers={"X-Gb-App": "exe/4.0"}).status_code == 426


def test_admin_sees_which_app_and_release_each_session_uses(client):
    admin = make_admin(client)
    tag = "exe/" + desktop_update.release_number() + "+42"
    r = client.post("/auth/login", json={"login": "admin", "password": "adminpass1"},
                    headers={"X-Gb-App": tag})
    assert r.status_code == 200, r.text
    rows = client.get("/admin/sessions", headers=admin).json()["sessions"]
    apps = {s["app"] for s in rows}
    assert "exe " + desktop_update.release_number() in apps, apps
