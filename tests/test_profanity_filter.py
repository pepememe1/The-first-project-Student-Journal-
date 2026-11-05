"""
test_profanity_filter.py — цензура мата (profanity_filter.py, корень репо).

Список слов в тестах — минимально необходимый для проверки МЕХАНИЗМА (нормализация,
устойчивость к обходу, границы слов), а не аудит полноты словаря (полных словарей
не существует, см. докстринг модуля).
"""
import time

from profanity_filter import MESSENGER_SAFE_MASK, censor, find_spans


def test_plain_word_is_censored():
    assert censor("ты хуй") == "ты ***"


def test_declined_forms_caught_by_root():
    """Поиск по корню — ловит склонения без явного перечисления каждой формы."""
    assert find_spans("нахуярил")
    assert find_spans("охуеть")
    assert find_spans("ебаный")


def test_stretched_letters_caught():
    assert censor("хууууй") == "*" * len("хууууй")


def test_spaced_out_letters_caught():
    assert find_spans("х у й")
    assert find_spans("х.у.й")
    assert find_spans("х-у-й")


def test_homoglyph_latin_letters_caught():
    """Латинские похожие буквы — типичный обход простого поиска подстроки. «cyka» —
    ВСЕ 4 буквы имеют прямой маппинг (c→с, y→у, k→к, a→а) = «сука» после нормализации."""
    assert find_spans("cyka")


def test_leetspeak_digits_caught():
    assert find_spans("cyk@")             # c→с, y→у, k→к, @→а = "сука"


def test_case_insensitive():
    assert censor("ХУЙ") == "***"
    assert censor("Хуй") == "***"


def test_whole_word_roots_do_not_false_positive_on_substrings():
    """Короткие двусмысленные корни («бля»,«сука») — только отдельным словом, не
    подстрокой: «бляха»/«сукно» — обычные русские слова, цензурить их неправильно."""
    assert not find_spans("бляха")
    assert not find_spans("сукно")
    assert not find_spans("сукровица")
    assert censor("бляха") == "бляха"


def test_substring_roots_do_match_inside_longer_words():
    """А вот однозначные корни («хуй», «пизд», «ебат») — подстрокой где угодно,
    т.к. легитимных русских слов с такой подстрокой нет."""
    assert find_spans("похуй")        # "по" + корень "хуй" встык
    assert find_spans("распиздяй")


def test_no_false_positive_on_clean_text():
    text = "Привет! Как дела? Сегодня хорошая погода, идём на пару по физике."
    assert not find_spans(text)
    assert censor(text) == text


def test_empty_and_none_safe():
    assert censor("") == ""
    assert find_spans("") == []
    assert not find_spans("")


def test_length_preserved_so_message_layout_does_not_shift():
    text = "это просто хуйня какая-то"
    out = censor(text)
    assert len(out) == len(text)


def test_overlapping_matches_collapse_to_longest_span():
    """«ёб» помечен whole_word — не должен плодить отдельное коротенькое совпадение
    внутри уже найденного более длинного («въебал» матчится через корень «въеб»)."""
    spans = find_spans("въебал")
    assert len(spans) == 1


# ── защита от ReDoS: буквы корня и класс разделителей не пересекаются, поэтому
# откат регулярки должен быть линейным, а не экспоненциальным — проверяем эмпирически
# на заведомо провокационном входе (тело сообщения и так ограничено 4000 символами
# до фильтра, но проверяем именно МЕХАНИЗМ, а не полагаемся только на лимит).
def test_no_catastrophic_backtracking_on_adversarial_input():
    adversarial = ("х" * 200 + "у" * 200 + "!" * 200) * 3 + "неподходящийсуффикс"
    started = time.monotonic()
    find_spans(adversarial)
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"поиск занял {elapsed:.2f}с — похоже на catastrophic backtracking"


def test_no_catastrophic_backtracking_on_max_length_message():
    adversarial = "хуо" * 1334   # ~4000 символов — реальный потолок _MAX_MSG_CHARS
    started = time.monotonic()
    find_spans(adversarial)
    elapsed = time.monotonic() - started
    assert elapsed < 1.0


def test_messenger_mask_is_markdown_safe():
    """Тело сообщения мессенджера рендерится markdownLite.js (**жирный**/*курсив*/
    __подчёркнутый__/~~зачёркнутый~~/`код`/#-заголовок/>-цитата/--список). Обычная
    звёздочка как маска — реальный найденный баг: два цензурируемых слова в одном
    сообщении дают два раздельных звёздочных прогона, и разметка может случайно
    склеить их через текст между ними в жирный/курсив (см. web/tests/
    markdownLite.censorMask.test.mjs — там же воспроизведён и сам баг). Маска
    мессенджера обязана не входить ни в один спецсимвол этого списка."""
    assert MESSENGER_SAFE_MASK not in "*_~#>-`"


# ── Ложные срабатывания на ОБЫЧНЫХ словах ───────────────────────────────────────────
# Найдено проверкой списком обычных русских слов: корни семейства «ебат/ебал/ебан» как
# подстрока цензурили 12 приличных фраз из 26. В журнале колледжа это видно сразу —
# преподаватель пишет «выгребал снег», собеседник получает «выгр████ снег», и объяснить
# это нечем. Ложное срабатывание тут хуже пропуска: пропущенный мат человек переживёт,
# а искажённое сообщение выглядит как поломка продукта.
_ORDINARY_WORDS = [
    # корень «ебал/ебат/ебан» после СОГЛАСНОЙ — часть другого корня, не приставка
    "выгребал", "погребал", "загребал", "сгребал", "подгребал", "подгребать",
    "колебал", "колебались", "хлебать", "нахлебался", "прихлебатель",
    "дебаты", "дебатировать", "небанальный", "Лебанон",
    # «педик» как подстрока съедал косметическую процедуру
    "педикюр", "педикюрша",
    # соседние безобидные слова с теми же буквами
    "лебедь", "вебинар", "ребус", "отребье", "потребность", "хлебобулочный",
    "требовал", "гребень",
]

# Настоящие формы: корень стоит в начале слова или после ПРИСТАВКИ (гласная/ъ перед ним).
_REAL_PROFANITY = [
    "ебать", "ебал", "ебаный", "наебал", "заебал", "уебал", "выебал",
    "доебался", "приебался", "объебал", "разъебал", "поебать", "ебуче",
]


def test_ordinary_words_are_not_censored():
    """Главная проверка правки: приличные слова обязаны доходить как есть."""
    for word in _ORDINARY_WORDS:
        assert censor(word, "█") == word, f"зацензурено зря: {word}"


def test_real_forms_are_still_censored():
    """Обратная сторона: сузив правило, легко «починить» фильтр до бесполезности."""
    for word in _REAL_PROFANITY:
        assert censor(word, "█") != word, f"мат прошёл: {word}"


def test_prefix_rule_is_about_the_letter_before_the_root():
    """Правило простое и его стоит закрепить явно: в настоящих формах перед корнем
    стоит гласная или твёрдый знак (конец приставки), в приличных словах — согласная
    из другого корня. «наЕбал» против «выгрЕБАЛ»."""
    assert find_spans("наебал")      # приставка «на»
    assert find_spans("объебал")     # приставка «объ»
    assert not find_spans("выгребал")  # «гр» — чужой корень
    assert not find_spans("колебал")   # «л» — чужой корень


# ── Расширение списка (найдено живой проверкой мессенджера) ─────────────────────────
def test_newly_added_slurs_are_caught():
    """Оскорбления, замеченные непроцензуренными в живой переписке — гомофобные,
    этнические и «мягкий» эвфемизм основного корня."""
    for word in ("хер", "елда", "еблан", "гомосек", "гомодрил", "чурка",
                "нигер", "негр"):
        assert find_spans(word), f"должно цензуриться: {word}"


def test_word_mode_slurs_do_not_eat_unrelated_words():
    """«хер» словом — «херес»/«херувим» не задеты (тот же принцип, что у «педик»/
    «педикюр» выше)."""
    assert not find_spans("херес")
    assert not find_spans("херувим")


def test_english_slur_latin_root_is_not_derailed_by_cyrillic_normalization():
    """«nigg» — латиницей, отдельно от кириллической гомоглиф-таблицы: она переводит
    ТОЛЬКО отдельные буквы («a»→«а»), не весь латинский алфавит, а корень без гласной
    на конце не зависит от того, что финальная буква слова превратится в кириллицу."""
    assert find_spans("nigga")
    assert find_spans("nigger")
    assert find_spans("niggers")
    #Растягивание/разрядка работают и для латинского корня — тот же механизм.
    assert find_spans("n-i-g-g-a")
    assert find_spans("niggga")
