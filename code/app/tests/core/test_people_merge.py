"""Объединение двух людей (2026-12-08): дубль из выписки и заведённый руками — один человек."""
from __future__ import annotations

import uuid

API = "/api/v1"


def cid() -> str:
    return str(uuid.uuid4())


def post(client, url, body=None, status=201):
    response = client.post(API + url, json=body)
    assert response.status_code == status, f"{url}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def get(client, url, status=200):
    response = client.get(API + url)
    assert response.status_code == status, f"{url}: {response.text}"
    return response.json()


def make(client, name, **extra):
    return post(client, "/people", {"client_id": cid(), "display_name": name, **extra})


def test_merge_moves_everything_and_drops_second(client, ids):
    short = make(client, "Бакыт", aliases=["Бакыт А."], notes="Друг.")
    full = make(client, "Асанов Бакыт", full_name="Асанов Бакыт", telegram="@bakyt_example")
    # у первого — угощение, у второго — займ и обещание
    treat = post(client, "/operations", {"client_id": cid(), "amount": -25000, "type": "expense",
                                         "category_id": ids.cat["food.treats"],
                                         "account_id": ids.acc["mbank"], "person_id": short["id"]})
    loan = post(client, "/operations", {"client_id": cid(), "amount": -500000, "type": "loan_out",
                                        "account_id": ids.acc["mbank"], "person_id": full["id"]})
    post(client, "/promises", {"client_id": cid(), "person_id": full["id"], "trigger": "soon"})

    preview = get(client, f"/people/{short['id']}/merge?from_id={full['id']}")
    assert preview["operations"] == 1 and preview["debt_events"] == 1 and preview["promises"] == 1

    out = post(client, f"/people/{short['id']}/merge",
               {"from_id": full["id"], "display_name": "Асанов Бакыт"}, status=200)
    assert out["display_name"] == "Асанов Бакыт"
    assert out["full_name"] == "Асанов Бакыт" and out["telegram"] == "@bakyt_example"   # пустое взято у второго
    assert out["notes"] == "Друг."
    assert out["owed_to_me"] == 500000                                               # займ переехал
    names = {a["alias"] for a in out["aliases"]}
    assert {"Бакыт А.", "Асанов Бакыт", "Бакыт"} <= names                           # оба имени узнаются импортом

    get(client, f"/people/{full['id']}", status=404)                                 # второго больше нет
    assert all(p["id"] != full["id"] for p in get(client, "/people?include_archived=true")["items"])
    dossier = get(client, f"/people/{short['id']}")
    assert len(dossier["events"]) == 1 and len(dossier["promises"]) == 1
    # угощение первого переименовано вместе с человеком, займ второго — тоже его
    assert get(client, f"/operations/{treat['operation']['id']}")["merchant"] == "Асанов Бакыт"
    assert get(client, f"/operations/{loan['operation']['id']}")["person_id"] == short["id"]


def test_merge_keeps_name_when_not_given_and_refuses_self(client):
    a = make(client, "Тимур")
    b = make(client, "Тимур Б.")
    post(client, f"/people/{a['id']}/merge", {"from_id": a["id"]}, status=422)
    post(client, f"/people/{a['id']}/merge", {"from_id": 999999}, status=404)
    out = post(client, f"/people/{a['id']}/merge", {"from_id": b["id"]}, status=200)
    assert out["display_name"] == "Тимур"
    assert "Тимур Б." in {x["alias"] for x in out["aliases"]}


def test_merge_into_the_other_direction(client):
    a = make(client, "Нурбек", aliases=["Нурбек С."])
    b = make(client, "Нурбек Садыков")
    out = post(client, f"/people/{b['id']}/merge", {"from_id": a["id"]}, status=200)
    assert {"Нурбек С.", "Нурбек"} <= {x["alias"] for x in out["aliases"]}
