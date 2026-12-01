"""Парсеры: выдуманные страницы и ячейки, и чей это счёт."""

import pytest

from budget.importer import cli, mbank_xls, simbank_pdf
from budget.importer.accounts import AccountNotFound, card_tails, resolve, statement_format
from budget.importer.base import UnsupportedFile, detect
from budget.importer.common import ParseError, to_tyiyn

NB = " "
PAGE = f"""ВЫПИСКА ПО КАРТЕ
Период: 01-11-2026 - 30-11-2026
Номер карты клиента: 000000****1234
Сумма расходных операций по карте: 1{NB}630,00 KGS
Сумма поступлений по карте: 30{NB}900,00 KGS
Дата Детали операции Сумма Плата за кредит Баланс после операции
02-11-2026
02:18:02
Покупка по QR -
Гипермаркет-"20" -600,00 - -126{NB}080,00
03-11-2026
15:43:03 Тест Т. -1{NB}030,00 30,00 -127{NB}110,00
Дата Детали операции Сумма Плата за
кредит
Баланс после
операции
04-11-2026
15:52:19 ElQR +30{NB}900,00 - -96{NB}210,00
"Дос-Кредобанк" ААК
https://simbank.kg"""


@pytest.mark.parametrize("raw, value", [("-126 080,62", -12608062), ("3 500,00", 350000),
                                        ("0,00", 0), (354.4, 35440), ("+92 400,00", 9240000)])
def test_amounts_with_non_breaking_spaces(raw, value):
    assert to_tyiyn(raw) == value


def test_simbank_page_multiline_details_and_fee():
    got = simbank_pdf.parse_pages([PAGE], "card")
    assert [(r.counterparty, r.amount, r.fee) for r in got] == [
        ('Гипермаркет-"20"', -60000, 0), ("Тест Т.", -103000, 3000), ("ElQR", 3090000, 0)]
    assert got[0].description == 'Покупка по QR - Гипермаркет-"20"'
    assert got[0].ts == "2026-11-02T02:18:02+06:00"
    assert got[1].line_key.startswith("card|2026-11-03T15:43:03+06:00|-100000|")


def test_simbank_totals_mismatch_is_an_error():
    with pytest.raises(ParseError):
        simbank_pdf.parse_pages([PAGE.replace("1 630,00 KGS", "1 700,00 KGS")], "card")


def test_simbank_broken_record_is_not_silently_skipped():
    with pytest.raises(ParseError):
        simbank_pdf.parse_pages([PAGE.replace("-600,00 - ", "")], "card")


def account(ident, code, name, kind="debit_card", **extra):
    return {"id": ident, "code": code, "name": name, "statement_label": None, "kind": kind, "sort": ident,
            "is_archived": 0, **extra}


def test_card_number_is_read_and_no_account_is_built_in():
    info = simbank_pdf.detect_info([PAGE])
    assert (info.parser, info.card_tail, info.account_code) == ("simbank_pdf", "1234", "")
    assert simbank_pdf.detect_info([PAGE.replace("000000****1234", "")]) is None


def test_bank_is_recognised_from_the_account_itself():
    assert statement_format(account(1, "a", "Симбанк кредитка")) == "simbank_pdf"   # «симбанк» содержит «мбанк»
    assert statement_format(account(1, "a", "Мбанк")) == "mbank_xls"
    assert statement_format(account(1, "a", "Копилка")) is None
    assert card_tails(account(1, "a", "Карта *1234", statement_label="Банк …5678")) == ["1234", "5678"]


def test_statement_goes_to_the_account_with_this_card():
    info = simbank_pdf.detect_info([PAGE])
    mine = [account(1, "first", "Симбанк *9999"), account(2, "second", "Моя карта *1234"), account(3, "cash", "Нал")]
    assert resolve(info, mine).account_code == "second"                          # хватает хвоста карты в названии
    assert resolve(info, mine, "second").account_code == "second"
    with pytest.raises(AccountNotFound):
        resolve(info, mine, "first")                                             # у выбранного другая карта
    with pytest.raises(AccountNotFound):
        resolve(info, mine[:1])                                                  # такой карты нет ни у кого
    with pytest.raises(AccountNotFound):
        resolve(info, [account(1, "a", "Карта *1234"), account(2, "b", "Ещё *1234")])   # двое — спрашиваем
    assert resolve(info, [account(1, "plain", "Рабочая")], "plain").account_code == "plain"   # выбрал сам


def test_statement_without_card_needs_one_account_of_that_bank():
    info = mbank_xls.detect_info([['ОАО "МБАНК"'], ["Дата", "Получатель/Плательщик", "Дебет", "Кредит", "Операция"]])
    one = [account(1, "m", "Мбанк", "bank"), account(2, "s", "Симбанк *1234")]
    assert resolve(info, one).account_code == "m"
    with pytest.raises(AccountNotFound):
        resolve(info, one + [account(3, "m2", "Мбанк бизнес", "bank")])
    assert resolve(info, one + [account(3, "m2", "Мбанк бизнес", "bank")], "m2").account_code == "m2"
    with pytest.raises(AccountNotFound):
        resolve(info, [account(1, "x", "Наличные", "cash")])


def test_mbank_cells_and_names():
    bank = 'ОАО "МБАНК"'
    cells = [[bank], ["Выписка из лицевого счета за период с 01.11.2026 по  30.11.2026"],
             ["Дата", "Получатель/Плательщик", "Дебет", "Кредит", "Операция"],
             ["01.11.2026 10:00", bank, "354,40", "0,00",
              "Оплата услуг. Получатель: Оплата по QR. Globus 1/Globus 1/Globus 1/354.40 id/"],
             ["02.11.2026 11:00", "Тест Т.", "0,00", "3 500,00", "Перевод по номеру телефона. 99600/ Тест Т./"],
             ["Зачисления за период:", "3 500,00"], ["Списания за период:", "354,40"]]
    info = mbank_xls.detect_info(cells)
    assert (info.parser, info.period_from, info.period_to) == ("mbank_xls", "2026-11-01", "2026-11-30")
    got = mbank_xls.parse_cells(cells)
    assert [(r.counterparty, r.amount) for r in got] == [("Globus 1", -35440), ("Тест Т.", 350000)]
    with pytest.raises(ParseError):
        mbank_xls.parse_cells(cells[:-1] + [["Списания за период:", "999,00"]])


@pytest.mark.parametrize("desc, name", [
    ('QR/"Кафе \\"Ромашка\\""/2026-11-30 14:07:13/MKSA-1', 'Кафе "Ромашка"'),
    ("Получатель: Перевод по QR. 99650/99650/O!Bank - Тест Т./1", "QR-перевод: O!Bank - Тест Т."),
    ("840\\855 836 3987\\GOOGLE *Google One\\ 248751000103177\\", "248751000103177"),
    ("Оплата услуг. Получатель: Homeline. 219/900.00", "Homeline"),
])
def test_mbank_counterparty(desc, name):
    assert mbank_xls.counterparty_name('ОАО "МБАНК"', desc) == name


@pytest.mark.parametrize("data", [b"", b"just text", b"%PDF-1.4 broken", b"\xd0\xcf\x11\xe0broken"])
def test_garbage_is_unsupported(data):
    with pytest.raises(UnsupportedFile):
        detect("x.pdf", data)


def test_cli_without_dry_run_writes_nothing(capsys):
    assert cli.main(["нет-такого.pdf"]) == 2
