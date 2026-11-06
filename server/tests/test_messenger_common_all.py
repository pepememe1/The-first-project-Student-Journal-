"""`__all__` мессенджера перечисляет ровно то, что объявляет `_common` (05.11.2026).

Список явный, чтобы его видела проверка типов. Прежде он вычислялся из `globals()`: забыть
имя было нельзя, но mypy не видел ни одного, и соседние модули давали 1626 ложных «имя не
определено». Этот тест возвращает прежнюю гарантию: имя, объявленное в модуле и не попавшее
в список, краснит прогон, а не роняет ручку NameError на бою."""
from app.routers.messenger import _common


def test_messenger_common_exports_everything_it_declares():
    declared = {k for k in vars(_common) if not k.startswith("__")}
    listed = set(_common.__all__)
    assert not declared - listed, "дописать в __all__: %s" % sorted(declared - listed)
    assert not listed - declared, "в модуле нет таких имён: %s" % sorted(listed - declared)
    assert len(_common.__all__) == len(listed), "имя в __all__ повторяется"
