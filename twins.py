"""Датчики-близнюки: будинок без датчика ↔ сусідній датчик Світлобота, який гасне й вмикається разом з ним.

Пост датчика приходить за секунди (юзербот слухає канали), а сайт ДТЕК показує аварію десь за годину. Коли зв'язок
будинку з датчиком підтверджено, людям у будинку одразу пишемо «схоже, зникло / з'явилось світло».
Зв'язки беремо: з ручного вибору людини, з відповідей на опитування («датчик погас — а у вас?»), зі звірки з
історією відключень будинків на сайті ДТЕК. Ні карти мереж, ні «хто від якої підстанції» — лише пара будинок ↔ датчик.
Специфікація: docs/superpowers/specs/2026-12-08-sensor-twins-design.md.
"""
import json
import re
from pathlib import Path

CHANNELS_PATH = Path(__file__).with_name("svitlobot_channels.json")

_CITY_WORDS = {"dnipro", "dnepr", "dp", "dnipr0"}


def slug_address(slug: str) -> tuple[str, str | None]:
    """Назва каналу -> (слова вулиці латиницею, номер будинку). «svitlobot_kalinova_47» -> («kalinova», «47»),
    «svitlobot_DneprYantarnaya_81_2» -> («yantarnaya», «81/2»). Номера немає — None."""
    s = re.sub(r"(?i)^svitlobot_?", "", slug)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)  # CamelCase -> слова
    s = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", s)  # «Myru51» -> «Myru 51»
    tokens = [t.lower() for t in re.split(r"[\s_\-]+", s) if t]
    nums: list[str] = []
    while tokens and re.fullmatch(r"\d+[a-zа-я]?", tokens[-1]):
        nums.insert(0, tokens.pop())
    words = [t for t in tokens if t not in _CITY_WORDS]
    return " ".join(words), ("/".join(nums) if nums else None)


def sensors(path: Path = CHANNELS_PATH) -> dict[str, dict]:
    """Датчики з відомою адресою: {канал: {provider, grp, street, house}}. Без адреси — у близнюках не беруть участі."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {ch: v for ch, v in raw.items() if v.get("street") and v.get("house")}
