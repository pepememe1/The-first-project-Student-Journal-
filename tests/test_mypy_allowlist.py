"""Список файлов mypy (`pyproject.toml [tool.mypy] files`) совпадает с кодом продукта.

`data/exports.py` удалили 01.09.2026, а из списка — нет. mypy при этом падает на «Cannot
read file» ДО проверки: целый месяц типы не проверялись вообще, а запуск выглядел как
«одна ошибка конфигурации», которую легко отложить. Найдено 02.10.2026.

Обратное направление — с 06.11.2026, когда под проверкой оказался весь продукт (и `tools/`:
там подпись OTA и сборка выпуска): новый модуль, не вписанный в список, mypy не смотрит
вовсе, и проверка молча сужается.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#Каталоги верхнего уровня вне проверки: тесты, архив, фронт, артефакты сборки.
_NOT_PRODUCT = {"tests", "archive", "web", "build", "dist", "nuitka_out", "assets",
                "graphify-out", "docs", "releases", "node_modules", "venv"}


def _mypy_files(text: str) -> list:
    section = text.split("[tool.mypy]", 1)[1].split("\n[", 1)[0]
    m = re.search(r"^files\s*=\s*\[(.*?)\]", section, re.S | re.M)
    assert m, "в [tool.mypy] нет списка files"
    return re.findall(r'"([^"]+)"', m.group(1))


def _missing(text: str) -> list:
    return [p for p in _mypy_files(text) if not os.path.isfile(os.path.join(ROOT, p))]


def _product_modules(root: str) -> set:
    """Модули продукта: всё `.py`, кроме тестов, `__init__` и каталогов из _NOT_PRODUCT."""
    out = set()
    for base, dirs, files in os.walk(root):
        rel = os.path.relpath(base, root).replace("\\", "/")
        parts = [] if rel == "." else rel.split("/")
        if parts and (parts[0] in _NOT_PRODUCT or parts[0].startswith(".")):
            dirs[:] = []
            continue
        if "tests" in parts or "__pycache__" in parts:
            dirs[:] = []
            continue
        for fn in files:
            if (fn.endswith(".py") and fn not in ("__init__.py", "conftest.py")
                    and not fn.startswith("test_")):
                out.add("/".join(parts + [fn]))
    return out


def test_every_mypy_file_exists():
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
        text = f.read()
    files = _mypy_files(text)
    assert len(files) >= 5, files
    assert _missing(text) == [], "mypy упадёт на чтении файла и не проверит ничего"


def test_reverse_a_deleted_file_is_noticed():
    fake = '[tool.mypy]\nfiles = ["grading.py", "data/exports.py"]\n\n[tool.other]\n'
    assert _missing(fake) == ["data/exports.py"]


def test_every_product_module_is_type_checked():
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
        listed = set(_mypy_files(f.read()))
    unlisted = sorted(_product_modules(ROOT) - listed)
    assert unlisted == [], "модуль продукта вне проверки типов — впишите в [tool.mypy] files"


def test_reverse_a_new_module_is_noticed(tmp_path):
    for rel in ("pkg/a.py", "pkg/__init__.py", "pkg/tests/test_a.py", "archive/old.py",
                "tools/build.py", "web/x.py", ".hidden/x.py", "root.py", "server/app/b.py"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
    assert _product_modules(str(tmp_path)) == {"pkg/a.py", "root.py", "server/app/b.py",
                                               "tools/build.py"}
