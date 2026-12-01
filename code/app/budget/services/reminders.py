"""Тексты напоминаний должникам — деловой стиль, как пишет кредитный отдел (отзыв владельца, п. 7).

Чистая функция: базу не читает и ничего никому не отправляет — текст копирует или пересылает сам владелец.
"""
from __future__ import annotations

from datetime import date

SIGNATURE = "С уважением,\nAb1emoney"
# что присылают старые клиенты → шаблон
TEMPLATE_BY_TONE = {"soft": "notice", "neutral": "due", "firm": "repeat",
                    "notice": "notice", "due": "due", "repeat": "repeat"}
TITLES = {"notice": "Уведомление о задолженности",
          "due": "Напоминание о сроке возврата задолженности",
          "repeat": "Повторное требование о погашении задолженности"}


def _day(value: date) -> str:
    return f"{value:%d.%m.%Y}"


def promised_text(due_from: date | None, due_to: date | None) -> str:
    if due_from and due_to and due_from != due_to:
        return f"с {_day(due_from)} по {_day(due_to)}"
    one = due_to or due_from
    return _day(one) if one else "не согласована"


def render(template: str, *, full_name: str, amount_text: str, since: date | None, due_from: date | None,
           due_to: date | None, today: date) -> str:
    last_day = due_to or due_from
    expired = bool(last_day and last_day < today)
    if template == "notice":
        intro = f"Уведомляем вас, что по состоянию на {_day(today)} за вами числится задолженность."
        request = ("Просим погасить задолженность в согласованный срок, а если срок не согласован — сообщить "
                   "дату оплаты. Если оплата уже произведена, пожалуйста, сообщите об этом.")
    elif template == "due":
        if expired:
            intro = "Напоминаем, что согласованный срок возврата задолженности истёк."
            request = "Просим погасить задолженность или сообщить новую дату оплаты."
        elif last_day:
            intro = "Напоминаем о сроке возврата задолженности."
            request = "Просим произвести оплату в указанный срок или заранее сообщить, если он изменится."
        else:
            intro = "Напоминаем о задолженности. Срок её возврата пока не согласован."
            request = "Просим сообщить дату, когда вы сможете погасить задолженность."
    else:
        intro = f"Повторно обращаемся по вопросу задолженности: на {_day(today)} она не погашена."
        request = ("Просим погасить задолженность в ближайшее время и в течение трёх календарных дней сообщить "
                   "точную дату оплаты. Если оплата уже произведена, пожалуйста, сообщите об этом.")
    promised = promised_text(due_from, due_to) + (" (срок истёк)" if expired else "")
    details = [f"ФИО: {full_name}", f"Сумма задолженности: {amount_text} сом",
               f"Дата образования задолженности: {_day(since) if since else 'не указана'}",
               f"Обещанная дата возврата: {promised}"]
    return "\n".join([TITLES[template], "", f"Уважаемый(ая) {full_name}!", "", intro, "", *details, "", request,
                      "", SIGNATURE])
