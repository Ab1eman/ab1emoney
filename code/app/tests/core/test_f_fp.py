"""Поток T, волна 2, часть FP «Разбор, выгрузка, импорт, копии».

Быстрый ввод (T5-2, T5-3, T1-5…7, T5-4, T5-14, T5-15, T5-16, T4-16), откат импорта вместе с выученными
правилами (T5-9), personal.json в обычной и зашифрованной копиях (T4-11 = T5-26).
Правила разбора выписок («конверт», MTravel) — в tests/importer/test_plan.py; Excel — tests/export/test_f_fp_xlsx.py.
"""
from __future__ import annotations

import json
import zipfile

import pytest

from budget import scope
from budget.db import Database
from budget.services import backup, encrypted_backup, imports as import_service, quickparse
from corelib import make_config

API = "/api/v1"


def parse(client, text, **extra):
    response = client.post(f"{API}/quick/parse", json={"text": text, **extra})
    assert response.status_code == 200, response.text
    return response.json()["drafts"]


def one(client, text):
    drafts = parse(client, text)
    assert len(drafts) == 1, drafts
    return drafts[0]


# ------------------------------------------------------------------ дата и время (T5-2, T5-3, T1-6)
@pytest.mark.parametrize("text, expected", [
    ("вчера 350 кофе", "2026-11-30T12:00:00+06:00"),
    ("позавчера 350 кофе", "2026-11-29T12:00:00+06:00"),
    ("05.12 700 аптека", "2026-12-05T12:00:00+06:00"),      # впереди до полугода — это ещё этот год
    ("3 декабря 800 кафе", "2026-12-03T12:00:00+06:00"),
    ("кофе 300 30.11", "2026-11-30T12:00:00+06:00"),
    ("кофе 300 вчера в 12:30", "2026-11-30T12:30:00+06:00"),
])
def test_extract_when(text, expected):
    cut, ts = quickparse.extract_when(text)
    assert ts == expected
    assert not any(ch.isdigit() for ch in cut.replace("300", "").replace("350", "").replace("700", "")
                   .replace("800", "")), cut     # слова про дату из текста убраны, суммы остались


def test_nothing_to_extract_for_plain_text():
    assert quickparse.extract_when("кофе 350") == ("кофе 350", None)
    assert quickparse.extract_when("кофе 5.12") == ("кофе 5.12", None)        # 5.12 без «.» после — это сумма
    assert quickparse.extract_when("12,50 жвачка") == ("12,50 жвачка", None)


def test_date_goes_into_draft_not_into_amount(client, ids):
    draft = one(client, "05.12 700 аптека")
    assert draft["amount"] == -70000 and draft["ts"] == "2026-12-05T12:00:00+06:00"
    assert one(client, "вчера 350 кофе")["ts"] == "2026-11-30T12:00:00+06:00"
    assert one(client, "кофе 350")["ts"] is None
    assert one(client, "12,50 жвачка")["amount"] == -1250


# ------------------------------------------------------------------ несколько записей без запятых (T1-7)
def test_several_entries_without_comma(client, ids):
    got = parse(client, "350 кофе 17 автобус")
    assert [d["amount"] for d in got] == [-35000, -1700]
    got = parse(client, "кофе 350 такси 200")
    assert [d["amount"] for d in got] == [-35000, -20000]
    # одна запись с двумя числами остаётся одной
    assert len(parse(client, "обед 350 с мбанка")) == 1


# ------------------------------------------------------------------ суммы (T1-5, T5-14, T5-15)
def test_amount_suffixes_percent_and_limit(client, ids):
    assert one(client, "350с кофе")["amount"] == -35000
    assert one(client, "350р кофе")["amount"] == -35000
    assert one(client, "кофе 5%")["missing"][0] == "amount"
    assert one(client, "99999999999 кофе")["amount"] is None
    assert one(client, "99999999999 кофе")["missing"][0] == "amount"


def test_saving_picks_savings_account_without_error(client, ids):
    draft = one(client, "отложил 1000")
    assert draft["type"] == "saving" and draft["amount"] == -100000
    assert draft["counter_account_id"] is not None and "counter_account_id" not in draft["missing"]


# ------------------------------------------------------------------ новый человек (T5-4)
def test_new_person_flag(client, ids):
    draft = one(client, "дал Саше 3000")
    assert draft["type"] == "loan_out" and draft["person_id"] is None and draft["new_person"] == "Саша"
    assert one(client, "Саша вернул 1000")["new_person"] == "Саша"
    made = client.post(f"{API}/people", json={"client_id": "fp-bakyt-0001", "display_name": "Бакыт", "relation": "friend"})
    assert made.status_code == 201, made.text
    friend = one(client, "дал Бакыту 3000")
    assert friend["person_id"] == made.json()["id"] and friend["new_person"] is None
    assert one(client, "кофе 300")["new_person"] is None


# ------------------------------------------------------------------ «Азия» по времени и неизвестное слово (T4-16, T5-16)
def test_asia_rule_follows_time_of_day(client, ids, db):
    from budget.importer.rules_seed import ASIA, WORK_HOURS

    with db.write() as conn:                     # правило владельца из seed классификатора (в тестовой базе его нет)
        conn.execute("INSERT INTO rules (priority, field, pattern, origin, set_type, set_category_id, active, "
                     "created_at, updated_at) VALUES (50, 'any', ?, 'classify', 'expense', ?, 1, '2026-12-01', '2026-12-01')",
                     (WORK_HOURS.marker() + ASIA, ids.cat["food.coffee"]))
    day = one(client, "04.12 азия 300 в 12:30")        # пятница, будни, днём
    evening = one(client, "04.12 азия 300 в 20:30")
    assert day["category_id"] == ids.cat["food.coffee"]
    assert evening["category_id"] == ids.cat["food.groceries"]


def test_unknown_word_offers_other_first(client, ids):
    draft = one(client, "12,50 жвачка")
    assert draft["category_id"] is None
    assert draft["category_alternatives"][0] == ids.cat["other.other"]


# ------------------------------------------------------------------ откат импорта убирает выученное (T5-9)
def _fake_import(db, rule_id, alias_id):
    """Импорт со строкой, на ответе по которой выучились правило и алиас (как после commit)."""
    with db.write() as conn:
        conn.execute("INSERT INTO imports (id, file_name, file_sha256, parser, account_id, status, created_at) "
                     "VALUES (900, 'x.xls', 'sha900', 'mbank_xls', 1, 'committed', '2026-12-01T09:00:00+06:00')")
        for n, learned in enumerate(({"kind": "rule", "id": rule_id}, {"kind": "alias", "id": alias_id},
                                     {"kind": "rule", "id": 1})):      # третье — правило не «learned»: не трогаем
            conn.execute("INSERT INTO statement_lines (import_id, account_id, line_key, ts, amount, raw, decision) "
                         "VALUES (900, 1, ?, '2026-12-01T10:00:00+06:00', -100, ?, 'new')",
                         (f"k{n}", json.dumps({"learned": learned})))


def test_unlearn_removes_learned_rule_and_alias_only(db, config):
    from corelib import owner_scope

    with owner_scope():
        with db.write() as conn:
            conn.execute("INSERT INTO rules (priority, field, pattern, origin, set_type, active, created_at, updated_at) "
                         "VALUES (500, 'any', 'ТестНаучил', 'learned', 'expense', 1, '2026-12-01', '2026-12-01')")
            rule_id = conn.execute("SELECT MAX(id) FROM rules").fetchone()[0]
            person = conn.execute("SELECT id FROM people ORDER BY id LIMIT 1").fetchone()[0]
            conn.execute("INSERT INTO person_aliases (person_id, alias, alias_norm, source, created_at) "
                         "VALUES (?, 'Тест Научил', 'тест научил', 'learned', '2026-12-01')", (person,))
            alias_id = conn.execute("SELECT MAX(id) FROM person_aliases").fetchone()[0]
            conn.execute("INSERT INTO rules (priority, field, pattern, origin, set_type, active, created_at, updated_at) "
                         "VALUES (60, 'any', 'Встроенное', 'classify', 'expense', 1, '2026-12-01', '2026-12-01')")
            seed_rule = conn.execute("SELECT MAX(id) FROM rules").fetchone()[0]
        _fake_import(db, rule_id, alias_id)
        with db.write() as conn:
            conn.execute("UPDATE statement_lines SET raw=? WHERE line_key='k2'",
                         (json.dumps({"learned": {"kind": "rule", "id": seed_rule}}),))
            import_service._unlearn(conn, 900, "import")
        with db.read() as conn:
            assert conn.execute("SELECT COUNT(*) FROM rules WHERE id=?", (rule_id,)).fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM person_aliases WHERE id=?", (alias_id,)).fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM rules WHERE id=?", (seed_rule,)).fetchone()[0] == 1


# ------------------------------------------------------------------ personal.json в копиях (T4-11 = T5-26)
PERSONAL = {"category_names": {"income.test": "Тестовый доход"}, "test_parent_name": "Тест Родитель"}


def _budget(tmp_path):
    """Папка бюджета с базой и personal.json — как у настоящего бюджета, но выдуманная."""
    folder = tmp_path / "budget"
    folder.mkdir()
    database = Database(folder / "budget.sqlite")
    database.init()
    personal = folder / "personal.json"
    personal.write_text(json.dumps(PERSONAL, ensure_ascii=False), encoding="utf-8")
    ctx = scope.BudgetCtx(budget_id=7, public_id="bfpbackuptest00", name="тест", role="owner", db=database,
                          folder=folder, personal_file=personal)
    return folder, database, ctx


def test_plain_backup_carries_personal_and_restore_puts_it_back(tmp_path):
    folder, database, ctx = _budget(tmp_path)
    made = backup.create(database, folder, 30, ctx.personal_path)
    with zipfile.ZipFile(folder / "backups" / made["name"]) as zf:
        names = zf.namelist()
        assert "personal.json" in names and "budget.sqlite" in names
        assert json.loads(zf.read("manifest.json"))["personal"] is True
        assert json.loads(zf.read("personal.json")) == PERSONAL
        assert "secrets.json" not in names                      # пароль и токен в копию не попадают
    ctx.personal_path.write_text('{"category_names": {}}', encoding="utf-8")            # после «аварии» файл другой
    result = backup.restore(folder / "backups" / made["name"], folder, ctx.personal_path)
    assert result["personal_restored"] is True
    assert json.loads(ctx.personal_path.read_text(encoding="utf-8")) == PERSONAL
    kept = next((folder / "backups").glob("before-restore-*")) / "personal.json"
    assert json.loads(kept.read_text(encoding="utf-8")) == {"category_names": {}}    # то, что стояло, не потеряно


def test_backup_without_personal_and_old_backup_keep_current_file(tmp_path):
    folder, database, ctx = _budget(tmp_path)
    ctx.personal_path.unlink()
    made = backup.create(database, folder, 30, ctx.personal_path)
    with zipfile.ZipFile(folder / "backups" / made["name"]) as zf:
        assert "personal.json" not in zf.namelist() and json.loads(zf.read("manifest.json"))["personal"] is False
    ctx.personal_path.write_text(json.dumps(PERSONAL), encoding="utf-8")
    result = backup.restore(folder / "backups" / made["name"], folder, ctx.personal_path)
    assert result["personal_restored"] is False
    assert json.loads(ctx.personal_path.read_text(encoding="utf-8")) == PERSONAL      # старая копия файл не стирает


def test_broken_personal_in_backup_is_refused(tmp_path):
    folder, database, ctx = _budget(tmp_path)
    made = backup.create(database, folder, 30, ctx.personal_path)
    path = folder / "backups" / made["name"]
    broken = folder / "backups" / "budget-2026-11-30T0900.zip"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(broken, "w") as dst:
        for item in src.namelist():
            dst.writestr(item, b"{not json" if item == "personal.json" else src.read(item))
    with pytest.raises(backup.RestoreError):
        backup.restore(broken, folder, ctx.personal_path)
    assert json.loads(ctx.personal_path.read_text(encoding="utf-8")) == PERSONAL      # рабочий файл цел


def test_encrypted_backup_contains_personal(tmp_path):
    folder, database, ctx = _budget(tmp_path)
    encrypted_backup.set_password(folder, "пароль-для-теста-1")
    target = encrypted_backup.make(ctx)
    assert target is not None and target.suffix == ".ab1e"
    plain = encrypted_backup.decrypt(target.read_bytes(), "пароль-для-теста-1")
    unpacked = tmp_path / "plain.zip"
    unpacked.write_bytes(plain)
    with zipfile.ZipFile(unpacked) as zf:
        assert json.loads(zf.read("personal.json")) == PERSONAL
    ctx.personal_path.unlink()
    result = backup.restore(unpacked, folder, ctx.personal_path)       # restore принимает расшифрованный zip как есть
    assert result["personal_restored"] and json.loads(ctx.personal_path.read_text(encoding="utf-8")) == PERSONAL


# ------------------------------------------------------------------ CLI: backup → restore возвращает personal.json бюджета
def test_cli_restore_puts_personal_back_into_the_budget_folder(tmp_path, monkeypatch, capsys):
    import os
    import tempfile

    from budget.__main__ import main

    for name in ("TMP", "TEMP", "TMPDIR"):                            # main() переносит временную папку в data/_tmp
        monkeypatch.setenv(name, os.environ.get(name, tempfile.gettempdir()))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)       # monkeypatch вернёт всё на место после теста
    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BUDGET_PORT", "8987")                         # свободный порт: restore не работает при сервере
    monkeypatch.setenv("BUDGET_AUTH_MODE", "local")
    assert main(["backup"]) == 0                                       # первый запуск сам создаёт бюджет админа
    folder = next((tmp_path / "budgets").iterdir())
    personal = folder / "personal.json"
    personal.write_text(json.dumps(PERSONAL, ensure_ascii=False), encoding="utf-8")
    assert main(["backup"]) == 0
    name = max(p.name for p in (folder / "backups").glob("budget-*.zip") if zipfile.is_zipfile(p)
               and "personal.json" in zipfile.ZipFile(p).namelist())
    personal.write_text('{"category_names": {}}', encoding="utf-8")        # «авария»
    capsys.readouterr()
    assert main(["restore", name]) == 0
    assert json.loads(personal.read_text(encoding="utf-8")) == PERSONAL
    assert "personal.json" in capsys.readouterr().out
    assert not (tmp_path / "personal.json").exists()                  # в корень данных ничего не легло


# ------------------------------------------------------------------ имя нового человека — в именительном падеже
@pytest.mark.parametrize("name, case, expected", [
    ("Саше", "dat", "Саша"), ("Айбеку", "dat", "Айбек"), ("Нурлану", "dat", "Нурлан"), ("Арману", "dat", "Арман"),
    ("Марии", "dat", "Мария"), ("Бакыту", "dat", "Бакыт"), ("Марине", "dat", "Марина"), ("Андрею", "dat", "Андрей"),
    ("Игорю", "dat", "Игорь"), ("Айгерим", "dat", "Айгерим"),            # не уверены — как написано
    ("Бакыта", "gen", "Бакыт"), ("Алины", "gen", "Алина"), ("Саши", "gen", "Саша"),
    ("Марину", "acc", "Марина"), ("Нурлана", "acc", "Нурлан"), ("Сашу", "acc", "Саша"),
    ("Саша", "nom", "Саша"), ("Нурлан", "nom", "Нурлан"), ("Мария", "dat", "Мария"),
])
def test_nominative(name, case, expected):
    assert quickparse._nominative(name, case) == expected


@pytest.mark.parametrize("text, expected", [
    ("дал Саше 3000", "Саша"), ("дал Айбеку 3000", "Айбек"), ("дал Нурлану 3000", "Нурлан"),
    ("дал Марии 3000", "Мария"), ("взял у Бекболота 2000", "Бекболот"), ("Нурлан вернул 1000", "Нурлан"),
    ("за Марину 400 такси", "Марина"),
])
def test_new_person_name_is_nominative(client, ids, text, expected):
    assert one(client, text)["new_person"] == expected


# ------------------------------------------------------------------ рубли, несуществующая дата, слишком большая сумма
def test_rubles_are_not_silently_som(client, ids):
    for text in ("500 руб такси", "500 рублей такси", "такси 500 руб."):
        draft = one(client, text)
        assert draft["amount"] is None and draft["missing"][:2] == ["amount", "unsupported_currency"], text
    assert one(client, "350р кофе")["amount"] == -35000            # «р» — сомы, так решено
    assert one(client, "350 сом кофе")["amount"] == -35000


def test_rubles_line_does_not_take_another_number_as_amount(client, ids):      # T6-R3
    for text in ("500 руб такси 2 человека", "2 человека такси 500 руб", "такси 500 рублей x2"):
        draft = one(client, text)
        assert draft["amount"] is None and "unsupported_currency" in draft["missing"], text


def test_counter_words_are_not_an_amount(client, ids):                       # T6-R3
    assert one(client, "такси 500 2 человека")["amount"] == -50000
    assert one(client, "такси 2 человека 500")["amount"] == -50000
    assert one(client, "такси 500 x2")["amount"] == -50000
    assert one(client, "такси 500 × 2")["amount"] == -50000
    for text in ("такси 2 человека", "такси x2", "такси на двоих"):
        draft = one(client, text)
        assert draft["amount"] is None and "amount" in draft["missing"], text
        assert "unsupported_currency" not in draft["missing"], text
    assert one(client, "350с кофе")["amount"] == -35000            # «с» и обычные суммы не задеты


def test_impossible_date_is_an_error_not_an_amount(client, ids):
    draft = one(client, "31.02 300 кофе")
    assert draft["amount"] == -30000 and "bad_date" in draft["missing"] and draft["ts"] is None
    assert "31.02" not in (draft["comment"] or "")
    assert "bad_date" not in one(client, "05.12 300 кофе")["missing"]
    assert one(client, "12,50 жвачка")["amount"] == -1250          # 12.50 — не дата (месяца 50 нет)
    assert one(client, "12.50 жвачка")["amount"] == -1250


def test_too_large_amount_has_a_reason(client, ids):
    for text in ("99999999999 кофе", "2 000 000 000 кофе"):
        draft = one(client, text)
        assert draft["amount"] is None and draft["missing"][:2] == ["amount", "too_large"], text
    assert "too_large" not in one(client, "5000000 ноутбук")["missing"]
    assert one(client, "кофе")["missing"] == ["amount"]            # просто нет числа — без причины


# ------------------------------------------------------------------ «отложил» на счёт в другой валюте (T1-5)
def test_saving_counter_amount_in_target_currency(db, ids):
    from budget import money
    from budget.services import rates

    with db.read() as conn:
        som = dict(conn.execute("SELECT * FROM accounts WHERE currency='KGS' AND is_archived=0 ORDER BY id").fetchone())
        usd = dict(conn.execute("SELECT * FROM accounts WHERE currency='USD' AND is_archived=0 ORDER BY id").fetchone())
        rate = rates.rate_e4(conn, "USD", "2026-12-01")
        # рубли/сомы → доллары по курсу дня; в валюте счёта-получателя — ровно столько, сколько написали
        assert quickparse._saving_counter_amount(conn, -100100, None, som, usd, "2026-12-01") == \
            money.div_round(100100 * money.RATE_SCALE, rate)
        assert quickparse._saving_counter_amount(conn, -2000, "USD", som, usd, "2026-12-01") == 2000
        assert quickparse._saving_counter_amount(conn, -100100, None, som, som, "2026-12-01") is None


def test_saving_draft_prefers_same_currency_account_and_carries_amount(client, ids):
    from budget.schemas import QuickDraft

    draft = one(client, "отложил 1001")
    assert draft["type"] == "saving" and draft["counter_account_id"] is not None
    accounts = {a["id"]: a for a in client.get(f"{API}/accounts").json()["items"]}
    target, source = accounts[draft["counter_account_id"]], accounts[draft["account_id"]]
    if "counter_amount" in QuickDraft.model_fields:                  # поле вносит FM (заявка T1-5)
        if target["currency"] == source["currency"]:
            assert draft["counter_amount"] is None
        else:
            assert draft["counter_amount"] and draft["counter_amount"] > 0


# ------------------------------------------------------------------ decrypt-backup: пароль из окружения и stdin (T4-17)
def _cli_env(monkeypatch, tmp_path):
    import os
    import tempfile

    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, os.environ.get(name, tempfile.gettempdir()))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BUDGET_PORT", "8987")


def test_decrypt_backup_takes_password_from_env_or_stdin(tmp_path, monkeypatch):
    import io

    from budget.__main__ import main

    _cli_env(monkeypatch, tmp_path)
    secret = b"PK\x03\x04 pretend zip"
    source = tmp_path / "x.ab1e"
    source.write_bytes(encrypted_backup.encrypt(secret, "пароль-копии-777"))
    out = tmp_path / "x.zip"
    monkeypatch.setenv("BUDGET_BACKUP_PASSWORD", "пароль-копии-777")
    assert main(["decrypt-backup", str(source), "--out", str(out)]) == 0
    assert out.read_bytes() == secret
    out.unlink()
    monkeypatch.delenv("BUDGET_BACKUP_PASSWORD")
    monkeypatch.setattr("sys.stdin", io.StringIO("пароль-копии-777\n"))
    assert main(["decrypt-backup", str(source), "--out", str(out), "--password-stdin"]) == 0
    assert out.read_bytes() == secret
    out.unlink()
    monkeypatch.setattr("sys.stdin", io.StringIO("не тот пароль\n"))
    assert main(["decrypt-backup", str(source), "--out", str(out), "--password-stdin"]) == 1
    assert not out.exists()                                          # с неверным паролем файла нет
