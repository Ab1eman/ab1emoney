"""Фикстуры тестов ядра. Сами помощники и фикстуры — в corelib.py.

Имя «conftest» есть и у других частей (tests/export и т. д.): тесты ядра берут помощники только из
corelib, иначе при общем прогоне `from conftest import …` попадает в чужой файл.
Тесты бота (tests/bot/bot_support.py) загружают этот файл по пути и берут из него load_seed —
поэтому здесь переэкспортируется всё, а папка добавляется в sys.path самим файлом.
"""
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.append(_HERE)

from corelib import *  # noqa: E402,F401,F403 — и фикстуры, и помощники
