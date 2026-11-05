"""Здоровье кода: мёртвый код, копипаста, запутанные функции, врущие комментарии.

    py -3.11 -X utf8 tools/code_health.py dead            гейт CI: мёртвый Python, код выхода 1
    py -3.11 -X utf8 tools/code_health.py report [--out]  обзор для ревью, ничего не гейтит

`dead` берёт настройки vulture из pyproject.toml [tool.vulture], но в отчёт пускает только
функции, методы, классы, импорты и недостижимый код: неиспользуемые переменные и атрибуты
vulture находит в колонках моделей SQLAlchemy и полях openpyxl, и гейт из них был бы шумом.

`report` добавляет к этому knip (мёртвый код сайта, `web/knip.jsonc`), копипасту jscpd
(`.jscpd.json`), сложные функции ruff (C901) и комментарии, которые ссылаются на файл или
имя, которых в коде больше нет. Последнее — только подсказка: ссылка на API платформы или
на прежнее устройство в пояснении «почему» тоже попадёт в список.

Неиспользуемое, но нужное в будущем, переносится в archive/ (archive/README.md), а не
прячется в исключения.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSCPD = "jscpd@4.3.0"
# Порог сложности ruff для отчёта: на 30.10.2026 выше него девять функций, ниже — сотни.
MAX_COMPLEXITY = 25
GATED_TYPES = {"function", "method", "class", "property", "import", "unreachable_code"}


def _load_toml(path: Path) -> dict:
    try:
        import tomllib
    except ImportError:  # Python 3.10: tomli стоит из requirements-dev.txt
        import tomli as tomllib

    with path.open("rb") as fh:
        return tomllib.load(fh)


def dead_python() -> list[str]:
    try:
        from vulture import Vulture
    except ImportError:
        sys.exit("vulture не установлен: pip install -r requirements-dev.txt")
    cfg = _load_toml(ROOT / "pyproject.toml")["tool"]["vulture"]
    v = Vulture(ignore_names=cfg.get("ignore_names", []),
                ignore_decorators=cfg.get("ignore_decorators", []))
    # Пути — от корня репозитория, иначе шаблоны exclude («web/*») не совпадут.
    paths = [str(ROOT / p) for p in cfg["paths"]]
    exclude = [str(ROOT / p) for p in cfg.get("exclude", [])]
    v.scavenge(paths, exclude=exclude)
    found = []
    for item in v.get_unused_code(min_confidence=cfg.get("min_confidence", 60)):
        if item.typ not in GATED_TYPES:
            continue
        rel = Path(item.filename).resolve().relative_to(ROOT).as_posix()
        found.append(f"{rel}:{item.first_lineno}: {item.message}")
    return sorted(found)


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    exe = shutil.which(cmd[0])
    if exe is None:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]} не найден в PATH")
    return subprocess.run([exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def dead_web() -> str:
    if not (ROOT / "web" / "node_modules" / "knip").exists():
        return "knip не установлен: cd web && npm ci"
    r = _run(["npm", "run", "--silent", "knip", "--", "--reporter", "compact"], ROOT / "web")
    return (r.stdout + r.stderr).strip() or "чисто"


def duplicates(out: Path) -> str:
    r = _run(["npx", "--yes", JSCPD, ".", "--config", ".jscpd.json", "--reporters", "json",
              "--output", str(out / "jscpd")], ROOT)
    report = out / "jscpd" / "jscpd-report.json"
    if not report.exists():
        return f"jscpd не отработал: {(r.stderr or r.stdout).strip()[:300]}"
    data = json.loads(report.read_text(encoding="utf-8"))
    lines = []
    for c in sorted(data["duplicates"], key=lambda c: c["firstFile"]["start"] - c["firstFile"]["end"]):
        a, b = c["firstFile"], c["secondFile"]
        lines.append(f"{a['end'] - a['start']:>4} строк  {a['name']}:{a['start']}  ==  {b['name']}:{b['start']}")
    return "\n".join(lines) or "чисто"


def complexity() -> str:
    r = subprocess.run([sys.executable, "-m", "ruff", "check", ".", "--select", "C901",
                        "--config", f"lint.mccabe.max-complexity={MAX_COMPLEXITY}",
                        "--output-format", "concise", "--no-cache", "--exclude",
                        "archive,tests,server/tests,graphify-out"],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return "\n".join(ln for ln in r.stdout.splitlines() if "C901" in ln) or "чисто"


_TOKEN = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_BACKTICK = re.compile(r"`([^`\n]{2,80})`")
_JS_COMMENT = re.compile(r"(?<!:)//[^\n]*|/\*.*?\*/|<!--.*?-->", re.S)
_SKIP = ("archive/", "graphify-out/", "docs/", "web/android/app/src/main/assets/")
_CODE_EXT = {".py", ".js", ".mjs", ".vue", ".sh", ".ps1", ".java", ".toml", ".yml", ".json", ".html",
             ".xml", ".gradle"}


def _split_py(src: str) -> tuple[str, list[tuple[int, str]]]:
    code, notes = [], []
    try:
        for t in tokenize.generate_tokens(io.StringIO(src).readline):
            if t.type == tokenize.COMMENT:
                notes.append((t.start[0], t.string))
            elif t.type == tokenize.STRING and t.string.lstrip("rbuRBUfF").startswith(('"""', "'''")):
                notes.append((t.start[0], t.string))
            else:
                code.append(t.string)
    except (tokenize.TokenError, SyntaxError):
        return src, []
    return " ".join(code), notes


def stale_comments() -> list[str]:
    files = [f for f in subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                                       text=True, encoding="utf-8").stdout.splitlines()
             if not f.startswith(_SKIP) and Path(f).suffix in _CODE_EXT]
    known_files = {Path(f).name for f in files} | {Path(f).stem for f in files}
    code_names: set[str] = set()
    notes: list[tuple[str, int, str]] = []
    for f in files:
        src = (ROOT / f).read_text(encoding="utf-8", errors="ignore")
        suffix = Path(f).suffix
        if suffix == ".py":
            code, found = _split_py(src)
        elif suffix in {".js", ".mjs", ".vue", ".java"}:
            found = [(src.count("\n", 0, m.start()) + 1, m.group(0)) for m in _JS_COMMENT.finditer(src)]
            code = _JS_COMMENT.sub(" ", src)
        else:
            found, code = [], src
        code_names.update(_TOKEN.findall(code))
        if "tests/" not in f:
            notes.extend((f, line, text) for line, text in found)
    external = set(_load_toml(ROOT / "pyproject.toml")["tool"]["code_health"]["external_names"])
    out = []
    for f, line, text in notes:
        for m in _BACKTICK.finditer(text):
            ref = m.group(1).strip()
            if ref.startswith("."):  # расширение или dot-файл, а не ссылка на наш код
                continue
            path_ref = ref.split()[0].split("::")[0].rstrip(",.;:)")
            if re.search(r"\w\.(py|js|vue|mjs|sh|ps1)$", path_ref) and not re.search(r"[*<{]", path_ref):
                if Path(path_ref).name not in known_files and not (ROOT / path_ref).exists():
                    out.append(f"{f}:{line}: нет файла `{ref}`")
                continue
            core = re.sub(r"\(.*", "", ref).split(".")[-1]
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{3,}", core) or core.startswith("__"):
                continue
            # Исключение библиотеки называют, когда объясняют, что ловят: нашим кодом оно не бывает.
            if re.search(r"(Error|Exception|Warning|Disconnected)$", core):
                continue
            if core not in code_names and core not in known_files and core not in external:
                out.append(f"{f}:{line}: нет имени `{ref}`")
    return sorted(set(out))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=["dead", "report"])
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "code-health",
                    help="куда класть отчёт jscpd (по умолчанию build/code-health)")
    args = ap.parse_args()

    dead = dead_python()
    if args.mode == "dead":
        print("\n".join(dead) or "мёртвого Python-кода нет")
        return 1 if dead else 0

    args.out.mkdir(parents=True, exist_ok=True)
    sections = [
        ("Мёртвый Python (vulture)", "\n".join(dead) or "чисто"),
        ("Мёртвый код сайта (knip)", dead_web()),
        (f"Сложные функции (ruff C901 > {MAX_COMPLEXITY})", complexity()),
        ("Копипаста (jscpd)", duplicates(args.out)),
        ("Комментарии со ссылкой на то, чего нет", "\n".join(stale_comments()) or "чисто"),
    ]
    for title, body in sections:
        print(f"\n== {title}\n{body}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
