"""Состав библиотек локального сервера в релизном Windows-клиенте."""

import re
from pathlib import Path


def test_nuitka_carries_the_office_readers_and_their_dependencies():
    script = (Path(__file__).resolve().parents[1] / "build_nuitka.sh").read_text(encoding="utf-8")
    vendor = re.search(r'^VENDOR="([^"]+)"', script, re.MULTILINE)
    assert vendor is not None
    packages = set(vendor.group(1).replace("\\", "").split())

    # Локальный сервер исполняется из сырых файлов. При упаковке целых пакетов
    # вместе с docx уезжают шаблоны, а вместе с lxml — Windows-расширения.
    assert {"openpyxl", "et_xmlfile", "docx", "lxml"} <= packages


def test_nuitka_carries_the_xml_submodules_used_by_office():
    script = (Path(__file__).resolve().parents[1] / "build_nuitka.sh").read_text(encoding="utf-8")
    assert "--include-package=xml" in script
