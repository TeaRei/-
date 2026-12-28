"""Колода, расклады и честный случайный выбор карт."""
import secrets

MAJOR = [
    ("fool", "Шут"), ("magician", "Маг"), ("high_priestess", "Верховная Жрица"),
    ("empress", "Императрица"), ("emperor", "Император"), ("hierophant", "Иерофант"),
    ("lovers", "Влюблённые"), ("chariot", "Колесница"), ("strength", "Сила"),
    ("hermit", "Отшельник"), ("wheel_of_fortune", "Колесо Фортуны"), ("justice", "Справедливость"),
    ("hanged_man", "Повешенный"), ("death", "Смерть"), ("temperance", "Умеренность"),
    ("devil", "Дьявол"), ("tower", "Башня"), ("star", "Звезда"), ("moon", "Луна"),
    ("sun", "Солнце"), ("judgement", "Суд"), ("world", "Мир"),
]
SUITS = [("wands", "Жезлов"), ("cups", "Кубков"), ("swords", "Мечей"), ("pentacles", "Пентаклей")]
RANKS = [
    ("ace", "Туз"), ("two", "Двойка"), ("three", "Тройка"), ("four", "Четвёрка"),
    ("five", "Пятёрка"), ("six", "Шестёрка"), ("seven", "Семёрка"), ("eight", "Восьмёрка"),
    ("nine", "Девятка"), ("ten", "Десятка"), ("page", "Паж"), ("knight", "Рыцарь"),
    ("queen", "Королева"), ("king", "Король"),
]

# id карты = имя файла картинки без расширения
DECK = {f"major_{i:02d}_{s}": {"name": n, "suit": "major", "num": i} for i, (s, n) in enumerate(MAJOR)}
DECK.update({
    f"{suit}_{i:02d}_{rank}": {"name": f"{rn} {sn}", "suit": suit, "num": i}
    for suit, sn in SUITS for i, (rank, rn) in enumerate(RANKS, 1)
})

SPREADS = {
    "day": {"title": "Карта дня", "about": "Настрой и подсказка на сегодня. Вопрос не нужен.",
            "positions": ["Карта дня"], "question": False},
    "one": {"title": "Одна карта", "about": "Короткий ответ на один конкретный вопрос.",
            "positions": ["Ответ"], "question": True},
    "three": {"title": "Три карты", "about": "Прошлое, настоящее и будущее твоей ситуации.",
              "positions": ["Прошлое", "Настоящее", "Будущее"], "question": True},
    "five": {"title": "Пять карт", "about": "Подробный разбор: что мешает, что помогает, к чему идёт.",
             "positions": ["Суть", "Что мешает", "Что помогает", "Совет", "К чему идёт"], "question": True},
}

# Новогодний подарок. Лежит отдельно от SPREADS, чтобы не попасть в список обычных раскладов
YEAR = {"title": "Расклад на 2027 год", "positions": [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]}

_rng = secrets.SystemRandom()


def info(spread: str) -> dict:
    return YEAR if spread == "year" else SPREADS[spread]


def draw(spread: str) -> list:
    """Карты без повторов, каждая может выпасть перевёрнутой."""
    positions = info(spread)["positions"]
    return [{"id": cid, "reversed": bool(_rng.getrandbits(1)), "position": pos}
            for cid, pos in zip(_rng.sample(list(DECK), len(positions)), positions)]
