"""Разбивки по группам, местам и людям (п. 20) и объединение разных написаний мест."""
from __future__ import annotations

import re
import uuid

import pytest

from budget.services import places

API = "/api/v1"


def cid() -> str:
    return str(uuid.uuid4())


def get(client, url):
    response = client.get(API + url)
    assert response.status_code == 200, f"{url}: {response.text}"
    return response.json()


def send(client, method, url, body=None, status=200):
    response = client.request(method, API + url, json=body)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def split(client, query=""):
    return get(client, f"/reports/breakdown?{query}")


def report(client, month):
    return get(client, f"/reports/month?month={month}")


def spend(client, ids, merchant, amount=29000, **extra):
    body = {"client_id": cid(), "amount": -amount, "type": "expense", "category_id": ids.cat["food.coffee"],
            "account_id": ids.acc["mbank"], "merchant": merchant, **extra}
    return send(client, "POST", "/operations", body, 201)["operation"]


def row(rows, name):
    return next(r for r in rows if r["name"] == name)


# ------------------------------------------------------------------ цифры сходятся с отчётами месяцев
def test_default_window_is_six_months_and_matches_reports(client):
    data = split(client, "month=2026-11")
    assert [m["month"] for m in data["by_month"]] == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    for point in data["by_month"]:
        assert point["total"] == report(client, point["month"])["real_expenses"], point["month"]
    assert data["total"] == sum(m["total"] for m in data["by_month"])
    assert data["count"] == sum(m["count"] for m in data["by_month"])
    assert data["month_total"] == report(client, "2026-11")["real_expenses"]
    assert data["prev_month_total"] == report(client, "2026-10")["real_expenses"]
    assert data["delta_pct"] == round(100 * (data["month_total"] - data["prev_month_total"]) / data["prev_month_total"])
    assert data["prev_to_date_total"] is None


def test_every_cut_adds_up(client):
    data = split(client, "month=2026-11&from=2026-11&to=2026-11")
    nov = report(client, "2026-11")
    assert data["total"] == nov["real_expenses"]
    assert sum(c["total"] for c in data["categories"]) == data["total"]
    by_group: dict[str, int] = {}
    for c in data["categories"]:
        by_group[c["group_code"]] = by_group.get(c["group_code"], 0) + c["total"]
    assert by_group == {g["code"]: g["total"] for g in nov["groups"]}
    assert len(data["days"]) == 30 and sum(d["total"] for d in data["days"]) == data["month_total"]
    assert len(data["by_weekday"]) == 7 and len(data["by_hour"]) == 24
    bought = sum(x["total"] for x in data["by_weekday"])
    assert bought == sum(x["total"] for x in data["by_hour"]) >= data["total"]          # возвраты сюда не входят
    assert sum(x["count"] for x in data["by_weekday"]) == data["count"]
    assert data["avg_check"] == round(bought / data["count"])
    fees = next((c["total"] for c in data["categories"] if c["code"] == "bank.fee3"), 0)
    operations_ = get(client, "/operations?month=2026-11&type=expense&limit=500")["items"]
    loose = -sum(o["amount_kgs"] for o in operations_            # переводы людям без привязки к человеку
                 if not (o["place_key"] or o["person_id"] or o["is_fee"]))
    assert sum(p["total"] for p in data["places"]) + sum(p["total"] for p in data["people"]) + fees + loose \
        == data["total"]
    assert all(r["series"] == [r["total"]] for r in data["categories"] + data["places"] + data["people"])
    assert data["first_day"] >= "2026-11-01" and data["last_day"] <= "2026-11-30"


def test_averages(client):
    data = split(client, "month=2026-11")
    assert data["avg_month"] == round(data["total"] / 6)                  # все шесть месяцев закончились
    assert data["avg_day"] == round(data["month_total"] / 30)


def test_running_month(client, set_now):
    set_now("2026-11-10T20:00:00+06:00")
    data = split(client)
    assert data["month"] == "2026-11" and data["by_month"][-1]["month"] == "2026-11"
    assert data["avg_day"] == round(data["month_total"] / 10)
    complete = [m["total"] for m in data["by_month"][:-1]]
    assert data["avg_month"] == round(sum(complete) / len(complete))      # идущий месяц в среднее не входит
    october = split(client, "month=2026-10&from=2026-10&to=2026-10")
    assert data["prev_to_date_total"] == sum(d["total"] for d in october["days"][:10])


def test_months_before_the_records_do_not_lower_the_average(client):
    data = split(client, "month=2026-07&from=2026-01&to=2026-07")
    assert data["by_month"][0]["month"] >= "2026-06"


def test_month_outside_the_window_is_added(client):
    data = split(client, "month=2026-11&from=2026-06&to=2026-08")
    assert [m["month"] for m in data["by_month"]] == ["2026-06", "2026-07", "2026-08", "2026-11"]


# ------------------------------------------------------------------ отборы
def test_group_category_and_person_screens(client):
    everything = split(client, "month=2026-11")
    food = split(client, "month=2026-11&group=food")
    assert {c["group_code"] for c in food["categories"]} == {"food"}
    assert food["total"] == sum(c["total"] for c in everything["categories"] if c["group_code"] == "food")
    category = food["categories"][0]
    card = split(client, f"month=2026-11&category={category['code']}")
    assert (card["total"], card["count"]) == (category["total"], category["count"])
    assert [m["total"] for m in card["by_month"]] == category["series"]
    assert split(client, f"month=2026-11&category={category['category_id']}")["total"] == card["total"]
    someone = everything["people"][0]
    mine = split(client, f"month=2026-11&person={someone['person_id']}")
    assert mine["total"] == someone["total"] and mine["places"] == [] and someone["key"] == str(someone["person_id"])


def test_place_screen(client):
    place = row(split(client, "month=2026-11")["places"], "Куликовский")
    assert place["key"] == place["place_key"] and place["place"] == place["name"] and place["merchant_id"]
    assert place["group_code"] == "food" and place["category_code"].startswith("food.") and place["spellings"]
    card = split(client, f"month=2026-11&place={place['key']}")
    assert (card["total"], card["count"], card["avg_check"]) == (place["total"], place["count"], place["avg"])
    assert [m["total"] for m in card["by_month"]] == place["series"] and card["people"] == []
    history = get(client, f"/operations?month=2026-11&place={place['key']}")
    assert history["total"] > 0 and {o["place_key"] for o in history["items"]} == {place["key"]}
    assert get(client, "/operations?place=rffffffffffff")["total"] == 0


def test_returns_reduce_total_but_are_not_purchases(client, ids):
    assert split(client, "month=2027-03&from=2027-03&to=2027-03&category=food.coffee")["total"] == 0
    for amount, day in ((-50000, "05"), (-30000, "06"), (10000, "07")):
        send(client, "POST", "/operations", {"client_id": cid(), "amount": amount, "type": "expense",
                                             "merchant": "Куликовский", "category_id": ids.cat["food.coffee"],
                                             "ts": f"2027-03-{day}T10:00:00+06:00"}, 201)
    data = split(client, "month=2027-03&from=2027-03&to=2027-03&category=food.coffee")
    assert (data["total"], data["count"], data["avg_check"], data["returns"]) == (70000, 2, 40000, 10000)
    assert data["by_hour"][10] == {"total": 80000, "count": 2}
    assert [o["amount_kgs"] for o in data["largest"]] == [-50000, -30000]              # возврат не «крупная трата»


def test_largest_are_five_biggest_purchases(client):
    data = split(client, "month=2026-11")
    sizes = [-o["amount_kgs"] for o in data["largest"]]
    assert len(sizes) == 5 and sizes == sorted(sizes, reverse=True) and sizes[-1] > 0
    assert all(o["day"][:7] >= "2026-06" for o in data["largest"])


def test_place_icon_is_the_most_frequent_category(client, ids):
    for category, amount in (("food.coffee", 10000), ("food.coffee", 10000), ("food.groceries", 900000)):
        spend(client, ids, "Ларёк на углу", amount, category_id=ids.cat[category], ts="2027-03-05T10:00:00+06:00")
    place = row(split(client, "month=2027-03&from=2027-03&to=2027-03")["places"], "Ларёк на углу")
    assert (place["category_code"], place["group_code"]) == ("food.coffee", "food")


@pytest.mark.parametrize("raw", [
    "КУБАТ А.", "Эрлан М.", "Осмонова А. А.", "Ivan A.", "QR-перевод: Simbank", "QR-перевод: O!Bank - Тимур К.",
    "Перевод по номеру карты 220070******1234", "416958****1234", "Б***Т А***В", "Ivanov.Petr.T...",
    "Asanov.Bakyt", "Сариев Т. ELQR", "CASH IN ДОСКРЕДО",
])
def test_transfers_to_unlinked_people_are_not_places(client, ids, raw):
    op = spend(client, ids, raw)
    assert (op["place_key"], op["place_name"]) == (None, None)


@pytest.mark.parametrize("raw", ["SPAR 1", "Азия -85", "O!", "Оплата по QR Госуслуги", "СИСТЕМ О. Т. Й.",
                                 "ИП СЕТНИЯЗОВ САБИРЖАН Турсунжанович", "KFC - Моссовет", "Магазин у дома"])
def test_shops_are_still_places(client, ids, raw):
    assert spend(client, ids, raw)["place_key"]


def test_owner_rule_turns_a_name_into_a_place(client, ids):
    op = spend(client, ids, "Сетниязов С.")
    assert op["place_key"] is None
    made = send(client, "POST", "/merchants", {"name": "Лавка у Сетниязова", "aliases": [{"pattern": "Сетниязов С."}]},
                201)
    assert get(client, f"/operations/{op['id']}")["place_key"] == made["key"]


def test_bank_prefix_does_not_split_a_place(client, ids):
    keys = {spend(client, ids, name)["place_key"] for name in (
        "VTS ZIELINSKI & ROZEN", "ZIELINSKI & ROZEN", "WL *ZIELINSKI & ROZEN", "VTS RECR ZIELINSKI & ROZEN")}
    assert len(keys) == 1
    assert spend(client, ids, "VTS ZIELINSKI & ROZEN")["place_name"] == "ZIELINSKI & ROZEN"
    rows = split(client, "month=2026-12&from=2026-12&to=2026-12")["places"]
    assert [p["name"] for p in rows if p["key"] in keys] == ["ZIELINSKI & ROZEN"]
    made = send(client, "POST", "/merchants", {"name": "Z&R", "aliases": [{"pattern": "VTS ZIELINSKI & ROZEN"}]}, 201)
    assert spend(client, ids, "ZIELINSKI & ROZEN")["place_key"] == made["key"]


def test_empty_result_is_not_an_error(client):
    data = split(client, "month=2026-11&place=rffffffffffff")
    assert (data["total"], data["count"], data["avg_check"], data["first_day"], data["places"]) == (0, 0, 0, None, [])
    assert data["prev_month_total"] is None and data["delta_pct"] is None


@pytest.mark.parametrize("query", ["month=2026-13", "from=2026-12&to=2026-01", "from=вчера", "from=2000-01&to=2026-12",
                                   "group=food&category=food.cafe", "person=1&place=none"])
def test_bad_query(client, query):
    send(client, "GET", f"/reports/breakdown?{query}", status=422)


def test_meta_announces_breakdown_and_places(client):
    assert {"breakdown", "place"} <= set(get(client, "/meta")["features"])


# ------------------------------------------------------------------ места
@pytest.mark.parametrize("raw,place", [
    ("Куликовский", "Куликовский"), ("КД Куликовский ФМ Технопарк касса 1", "Куликовский"),
    ("KD Kulikovskiy FM Tehnopa", "Куликовский"), ("VTS KULIKOVSKII", "Куликовский"),
    ("КД Куликовский ФМ Азия Молл касса 2", "Куликовский"),      # длинное правило сильнее «азия»
    ("Азия", "Азия"), ("ASIA 20", "Азия"), ("TULPAR", "Тулпар (автобус)"), ("Тулпар", "Тулпар (автобус)"),
    ("MCafe КОФЕЙНЯ CAPITO (ТЕХНОПАРК)", "Capito"), ("MCafe Чайхана Нават Технопарк", "MCafe"),
    ('Гипермаркет-"05" (Горького- Алм)', "Гипермаркет"), ("WB Taxi.kg", "WB Taxi"), ("YANDEX.GO KG", "Yandex Go"),
    ("VTS RECR ANTHROPIC* CLAUD", "Claude (Anthropic)"),
])
def test_start_rules_join_obvious_spellings(client, ids, raw, place):
    op = spend(client, ids, raw)
    assert op["place_name"] == place and re.fullmatch(r"m\d+", op["place_key"])


def test_mall_is_not_the_asia_supermarket(client, ids):
    assert spend(client, ids, "ТРЦ Азия Молл(Ф-11)")["place_name"] == "ТРЦ Азия Молл(Ф-11)"


def test_key_never_contains_the_name_and_ignores_case(client, ids):
    first, second = spend(client, ids, "Лавка у дома"), spend(client, ids, "ЛАВКА  У ДОМА.")
    assert first["place_key"] == second["place_key"] and re.fullmatch(r"r[0-9a-f]{12}", first["place_key"])
    assert spend(client, ids, None)["place_key"] == "none"


def test_transfers_to_people_and_fees_are_not_places(client, ids):
    person = get(client, "/people")["items"][0]
    made = send(client, "POST", "/operations", {"client_id": cid(), "amount": -20000, "type": "expense",
                                                "category_id": ids.cat["food.treats"], "person_id": person["id"],
                                                "account_id": next(a["id"] for a in get(client, "/accounts")["items"]
                                                                  if a["kind"] == "credit_card")}, 201)
    assert made["operation"]["place_key"] is None and made["extra"][0]["place_key"] is None


def test_owner_joins_places_and_undoes_it(client, ids):
    one, two = spend(client, ids, "Пекарня Колос", 10000), spend(client, ids, "IP Ivanov kolos", 20000)
    assert one["place_key"] != two["place_key"]
    made = send(client, "POST", "/merchants", {"name": "Колос", "aliases": [
        {"pattern": "Пекарня Колос"}, {"pattern": "IP Ivanov kolos"}]}, 201)
    assert (made["count"], made["total"], len(made["spellings"])) == (2, 30000, 2)
    assert {get(client, f"/operations/{o['id']}")["place_key"] for o in (one, two)} == {made["key"]}   # и прошлые
    renamed = send(client, "PATCH", f"/merchants/{made['id']}", {"version": 1, "name": "Пекарня «Колос»"})
    assert get(client, f"/operations/{one['id']}")["place_name"] == renamed["name"]
    alias = next(a for a in renamed["aliases"] if a["pattern"] == "IP Ivanov kolos")
    send(client, "DELETE", f"/merchants/{made['id']}/aliases/{alias['id']}", status=204)
    assert get(client, f"/operations/{two['id']}")["place_key"] == two["place_key"]
    send(client, "DELETE", f"/merchants/{made['id']}", status=204)
    assert get(client, f"/operations/{one['id']}")["place_key"] == one["place_key"]
    assert get(client, f"/operations/{one['id']}")["merchant"] == "Пекарня Колос"          # запись не переписана


def test_new_merchant_without_patterns_collects_its_exact_name(client, ids):
    op = spend(client, ids, "Дордой")
    made = send(client, "POST", "/merchants", {"name": "Дордой"}, 201)
    assert get(client, f"/operations/{op['id']}")["place_key"] == made["key"]


def test_one_spelling_belongs_to_one_place(client):
    items = get(client, "/merchants")["items"]
    first, second = row(items, "Куликовский"), row(items, "Тулпар (автобус)")
    clash = send(client, "POST", f"/merchants/{second['id']}/aliases", {"pattern": "Куликов", "match": "word"}, 409)
    assert clash["error"]["details"]["merchant_id"] == first["id"]
    send(client, "POST", "/merchants", {"name": "куликовский"}, 409)
    again = send(client, "POST", f"/merchants/{first['id']}/aliases", {"pattern": "куликов", "match": "word"}, 201)
    assert again["id"] in {a["id"] for a in first["aliases"]}                    # повтор из очереди — не ошибка
    send(client, "POST", f"/merchants/{first['id']}/aliases", {"pattern": "ку", "match": "word"}, 422)


def test_merchant_list_search_and_totals(client):
    items = get(client, "/merchants")["items"]
    assert items == sorted(items, key=lambda m: (-m["total"], m["name"]))
    bus = row(items, "Тулпар (автобус)")
    assert bus["count"] > 100 and "TULPAR" in bus["spellings"]
    assert [m["name"] for m in get(client, "/merchants?q=tulpar")["items"]] == ["Тулпар (автобус)"]


def test_deleted_start_rule_does_not_come_back(client, db):
    bus = row(get(client, "/merchants")["items"], "Тулпар (автобус)")
    send(client, "DELETE", f"/merchants/{bus['id']}", status=204)
    with db.write() as conn:
        assert places.seed(conn) == []
    assert all(m["name"] != bus["name"] for m in get(client, "/merchants")["items"])
