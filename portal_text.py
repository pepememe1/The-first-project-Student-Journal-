"""Нормализация текста ячеек расписания и учебного плана."""

import unicodedata

_LAYOUT_CHARS = str.maketrans({"\u200b": " ", "\u00ad": None, "\ufeff": None})


def normalize_table_text(text: str) -> str:
    """Убирает артефакты вёрстки и сохраняет значимую пунктуацию ячейки."""
    normalized = unicodedata.normalize("NFC", text.translate(_LAYOUT_CHARS))
    return " ".join(normalized.split())
