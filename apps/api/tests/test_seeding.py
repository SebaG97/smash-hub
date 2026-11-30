"""Seeding (Mission 05). Automated tests never call start.gg."""

import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from accounts import LEGACY_EXPIRES
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.main import create_app
from app.seeding import service, startgg
from app.seeding.engine import Parameters, apply_overrides, compute
from app.seeding.models import SeedingAuditEntry, SeedingProject, SeedingRun, SeedingSet

KEY = "k" * 32
START = datetime(2026, 1, 1, tzinfo=UTC)
EVENT = datetime(2026, 6, 1, tzinfo=UTC)
ENTRANTS = [
    dict(player_id=p, gamer_tag=t)
    for p, t in (("1", "Ace"), ("2", "Bee"), ("3", "Cid"), ("4", "Dot"), ("5", "Eve"))
]


def a_set(
    n,
    winner,
    loser,
    *,
    day=10,
    online=False,
    event="e1",
    entrants=16,
    places=(1, 2),
    counted=True,
    country="PY",
):
    return dict(
        startgg_set_id=str(n),
        played_at=START + timedelta(days=day),
        startgg_event_id=event,
        tournament_name=f"T {event}",
        tournament_slug=None,
        event_entrants=entrants,
        online=online,
        country=country,
        p1_player_id=winner,
        p1_tag=winner,
        p1_placement=places[0],
        p2_player_id=loser,
        p2_tag=loser,
        p2_placement=places[1],
        winner_player_id=winner,
        classification="played" if counted else "dq",
        counted=counted,
    )


def dataset():
    sets = []
    n = 0
    for week in range(8):
        for w, losers in (("1", "234"), ("2", "34"), ("3", "4")):
            for loser in losers:
                n += 1
                sets.append(
                    a_set(
                        n, w, loser, day=7 * week + 1, event=f"e{week}", places=(int(w), int(loser))
                    )
                )
    sets.append(a_set(999, "3", "9", day=20, event="e2"))  # 9 is a merged ID of player 4
    sets.append(a_set(1000, "1", "2", day=200))  # outside window
    sets.append(a_set(1001, "2", "1", counted=False))  # DQ never counts
    return sets


def test_compute_orders_explains_and_respects_window_and_merges():
    rows, summary = compute(
        ENTRANTS, dataset(), merges={"9": "4"}, duplicates={}, window_start=START, window_end=EVENT
    )
    assert [r["gamer_tag"] for r in rows] == ["Ace", "Bee", "Cid", "Dot", "Eve"]
    assert summary["set_count"] == 8 * 6 + 1
    ace, dot, eve = rows[0], rows[3], rows[4]
    assert (ace["wins"], ace["losses"]) == (24, 0)
    assert dot["merged_sets"] == 1 and any("fusionados" in f for f in dot["flags"])
    assert eve["combined"] is None and eve["flags"] == ["sin datos: ubicar manualmente"]
    assert any("Glicko-2" in r for r in ace["reasons"]) and any(
        "Hasta dónde llegó" in r for r in ace["reasons"]
    )
    # Plain-language data: who they beat and lost to, with each rival's place.
    assert "Mejores victorias: Bee (2.º) ×8, Cid (3.º) ×8, Dot (4.º) ×8." in ace["reasons"]
    assert "No perdió ningún set." in ace["reasons"]
    assert "Perdió con: Ace (1.º) ×8, Bee (2.º) ×8, Cid (3.º) ×9." in dot["reasons"]
    assert "played_events" not in ace


def two_scenes():
    """Player "star" wins every event of a weak scene but loses when the scenes meet;
    "pro" sits third in a strong scene. Same field sizes everywhere."""
    strong, weak = ["top", "second", "pro", "s4", "s5"], ["star", "w2", "w3", "w4", "w5"]
    sets, n = [], 0
    for week in range(8):
        for scene, players in (("strong", strong), ("weak", weak)):
            for i, w in enumerate(players):
                for j in range(i + 1, len(players)):
                    n += 1
                    places, event = (i + 1, j + 1), f"{scene}{week}"
                    sets.append(a_set(n, w, players[j], day=7 * week, event=event, places=places))
    final = [("top", "star"), ("pro", "star"), ("s4", "star"), ("s5", "w2"), ("s4", "w3")]
    place = dict(top=1, pro=3, s4=4, s5=5, star=9, w2=9, w3=9)
    for w, lo in final:
        n += 1
        sets.append(a_set(n, w, lo, day=60, event="major", places=(place[w], place[lo])))
    return [dict(player_id=x, gamer_tag=x) for x in strong + weak], sets


def mixed_rows(parameters=None, sets=None, **kwargs):
    entrants, default = two_scenes()
    rows, _ = compute(
        entrants,
        default if sets is None else sets,
        merges={},
        duplicates={},
        window_start=START,
        window_end=EVENT,
        parameters=parameters or Parameters(method="mixed"),
        **kwargs,
    )
    return {r["player_id"]: r for r in rows}


def test_mixed_values_the_level_of_the_rivals_and_not_easy_titles():
    rows = mixed_rows()
    star, pro = rows["star"], rows["pro"]
    assert star["win_rate"] > pro["win_rate"]
    # "points" only looks at the number of entrants, so easy titles win there.
    assert star["ranks"]["points"] < pro["ranks"]["points"]
    assert pro["ranks"]["mixed"] < star["ranks"]["mixed"]
    value = {e["tournament"]: e["value"] for r in rows.values() for e in r["field_events"]}
    assert value["T strong7"] > value["T weak7"]
    # 80/20 by default, and the best of each part has 100.
    assert pro["mixed"] == pytest.approx(
        0.8 * pro["mixed_h2h"] + 0.2 * pro["mixed_placements"], abs=0.1
    )
    assert max(r["mixed_h2h"] for r in rows.values()) == 100
    assert max(r["mixed_placements"] for r in rows.values()) == 100
    assert pro["reasons"][1].startswith("Puntaje:") and "80 %" in pro["reasons"][1]
    assert any(x.startswith("Posiciones:") and "T strong7" in x for x in pro["reasons"])


def test_mixed_parameters_do_not_move_the_other_methods():
    base = mixed_rows()
    other = mixed_rows(
        Parameters(
            method="mixed",
            mixed_placement_weight=0,
            mixed_half_life_days=30,
            mixed_prior=2,
            mixed_top_events=1,
        )
    )
    for pid, row in base.items():
        for method, score in row["scores"].items():
            if method != "mixed":
                assert other[pid]["scores"][method] == score
        assert other[pid]["mixed"] == pytest.approx(other[pid]["mixed_h2h"], abs=0.1)


def test_mixed_handles_missing_placements_online_sets_and_guests():
    _, sets = two_scenes()
    rows = mixed_rows(sets=[dict(s, online=True) for s in sets])
    assert all(r["field_points"] == 0 and not r["field_events"] for r in rows.values())
    assert any("cuenta como 0" in x for x in rows["top"]["reasons"])
    unplaced = mixed_rows(sets=[dict(s, p1_placement=None, p2_placement=None) for s in sets])
    assert all(r["mixed_placements"] == 0 for r in unplaced.values())
    # A guest has no place, and the scale starts from the best local player.
    guests = mixed_rows(foreign={"top"})
    assert "mixed" not in guests["top"]["ranks"] and guests["top"]["scores"]["mixed"] is None
    assert max(r["mixed_h2h"] for p, r in guests.items() if p != "top") == 100
    assert all(r["mixed"] is None for r in mixed_rows(sets=[]).values())


def test_duplicates_are_excluded_and_overrides_pin_seeds():
    rows, _ = compute(
        ENTRANTS, dataset(), merges={}, duplicates={"5": "1"}, window_start=START, window_end=EVENT
    )
    assert "5" not in {r["player_id"] for r in rows}
    final = apply_overrides(
        rows,
        [
            dict(player_id="3", seed=1, reason="r", actor="a"),
            dict(player_id="1", seed=99, reason="r", actor="a"),
        ],
    )
    assert [r["gamer_tag"] for r in final] == ["Cid", "Bee", "Dot", "Ace"]
    assert [r["seed"] for r in final] == [1, 2, 3, 4]
    assert final[0]["override"]["reason"] == "r" and final[1]["override"] is None


def node(
    sid,
    *,
    game=1386,
    event=7,
    ts=None,
    state=3,
    scores=(3, 1),
    players=("1", "2"),
    winner=1,
    dq=False,
):
    slots = [
        {
            "entrant": {
                "id": i + 1,
                "name": p,
                "standing": {"placement": i + 1},
                "participants": [{"player": {"id": p}}],
            },
            "standing": {"stats": {"score": {"value": s}}},
        }
        for i, (p, s) in enumerate(zip(players, scores, strict=True))
    ]
    return {
        "id": sid,
        "state": state,
        "completedAt": ts or int((START + timedelta(days=3)).timestamp()),
        "winnerId": winner,
        "displayScore": "DQ" if dq else "3 - 1",
        "hasPlaceholder": False,
        "event": {
            "id": event,
            "numEntrants": 32,
            "isOnline": False,
            "startAt": None,
            "videogame": {"id": game},
            "tournament": {"name": "T", "slug": "tournament/t", "countryCode": "PY"},
        },
        "slots": slots,
    }


def test_normalize_filters_scope_and_classifies():
    nodes = [
        node(1),
        node(1),
        node(2, game=1),
        node(3, event=99),
        node(4, dq=True),
        node(5, ts=int((EVENT + timedelta(days=1)).timestamp())),
        node(6, scores=(None, None)),
    ]
    rows, excluded = startgg.normalize(
        nodes, videogame_id="1386", own_event_id="99", start=START, end=EVENT
    )
    assert {r["startgg_set_id"]: r["classification"] for r in rows} == {
        "1": "played",
        "4": "dq",
        "6": "played_unscored",
    }
    assert excluded == {"other_game": 1, "seeded_event": 1, "outside_window": 1}
    assert rows[0]["winner_player_id"] == "1" and rows[0]["counted"]


# ---------------------------------------------------------------- PostgreSQL + HTTP


@pytest.fixture
def project(db):
    with Session(db) as session:
        p = SeedingProject(
            slug="cs",
            name="Center",
            startgg_event_id="99",
            startgg_event_slug="tournament/t/event/e",
            startgg_videogame_id="1386",
            event_date=EVENT,
            window_start=START,
            merges={"9": "4"},
            duplicates={},
        )
        session.add(p)
        session.flush()
        service.replace_dataset(
            session,
            p,
            [
                dict(
                    startgg_entrant_id=f"x{e['player_id']}",
                    startgg_player_id=e["player_id"],
                    gamer_tag=e["gamer_tag"],
                )
                for e in ENTRANTS
            ],
            dataset(),
            cutoff=EVENT - timedelta(days=5),
        )
        session.flush()
        service.recalculate(session, p, "test")
        session.commit()
    return db


def client_for(db, admin_token=KEY, token=None):
    settings = Settings(
        _env_file=None,
        database_url="postgresql://unused:unused@localhost/test",
        admin_token=admin_token,
        admin_token_expires=LEGACY_EXPIRES,
        startgg_api_token=token,
    )
    return TestClient(create_app(settings, engine=db))


AUTH = {"Authorization": f"Bearer {KEY}", "X-Admin-Name": "Org <script>"}


def test_view_is_public_and_explains_data(project):
    with client_for(project) as client:
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert [s["gamer_tag"] for s in body["seeds"]][:2] == ["Ace", "Bee"]
        assert body["dataset"]["entrants"] == 5 and body["run"]["window_start"].startswith(
            "2026-01-01"
        )
        assert body["merges"] == [{"from_player_id": "9", "to_player_id": "4", "tag": "Dot"}]
        listed = client.get("/api/v1/seeding", headers=AUTH).json()[0]
        assert (listed["slug"], listed["startgg_event_slug"]) == ("cs", "tournament/t/event/e")
        assert client.get("/api/v1/seeding/nope", headers=AUTH).status_code == 404


def test_writes_require_admin_key(project):
    with client_for(project) as client:
        assert client.post("/api/v1/seeding/cs/recalculate", json={}).status_code == 401
        bad = {"Authorization": "Bearer " + "x" * 32}
        assert (
            client.put(
                "/api/v1/seeding/cs/overrides/3", json={"seed": 1, "reason": "test"}, headers=bad
            ).status_code
            == 401
        )
    # Without the key (or once it expired) only an administrator's session works.
    with client_for(project, admin_token=None) as client:
        assert (
            client.post("/api/v1/seeding/cs/recalculate", json={}, headers=AUTH).status_code == 401
        )


def test_move_reset_recalculate_export_and_audit(project):
    with client_for(project) as client:
        assert (
            client.get("/api/v1/seeding/cs/session", headers=AUTH).json()["actor"]
            == "clave:Org script"
        )
        r = client.put(
            "/api/v1/seeding/cs/overrides/3",
            json={"seed": 1, "reason": "conocido local"},
            headers=AUTH,
        )
        assert r.status_code == 200
        seeds = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        assert (
            seeds[0]["gamer_tag"] == "Cid" and seeds[0]["override"]["actor"] == "clave:Org script"
        )
        assert (
            client.put(
                "/api/v1/seeding/cs/overrides/3", json={"seed": 50, "reason": "xxx"}, headers=AUTH
            ).status_code
            == 422
        )
        # Recalculating keeps manual moves and applies a narrower window.
        r = client.post(
            "/api/v1/seeding/cs/recalculate",
            headers=AUTH,
            json={"window_start": "2026-01-20T00:00:00Z"},
        )
        assert r.status_code == 200
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["seeds"][0]["gamer_tag"] == "Cid" and body["run"]["set_count"] < 49
        assert (
            client.post(
                "/api/v1/seeding/cs/recalculate",
                headers=AUTH,
                json={"window_start": "2025-01-01T00:00:00Z"},
            ).status_code
            == 422
        )
        exported = client.get("/api/v1/seeding/cs/export.csv", headers=AUTH)
        rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("﻿"))))
        assert rows[0]["gamer_tag"] == "Cid" and rows[0]["manual"] == "sí"
        assert client.delete("/api/v1/seeding/cs/overrides/3", headers=AUTH).status_code == 200
        assert client.delete("/api/v1/seeding/cs/overrides/3", headers=AUTH).status_code == 422
        actions = [e["action"] for e in client.get("/api/v1/seeding/cs/audit", headers=AUTH).json()]
        assert actions[:4] == ["reset", "recalculate", "move", "recalculate"]


def test_refresh_replaces_dataset_and_recalculates(project, monkeypatch):
    async def fake_download(engine, project_id, client, start):
        entrants = [
            dict(startgg_entrant_id="x1", startgg_player_id="1", gamer_tag="Ace"),
            dict(startgg_entrant_id="x2", startgg_player_id="2", gamer_tag="Bee"),
        ]
        return entrants, [a_set(1, "2", "1")], {"other_game": 3}, EVENT - timedelta(days=1)

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(service, "_download", fake_download)
    monkeypatch.setattr(service, "StartGGClient", FakeClient)
    with client_for(project, token=SecretStr("t")) as client:
        app = client.app
        monkeypatch.setattr(
            service.threading,
            "Thread",
            lambda target, args, **kw: type("T", (), {"start": lambda self: target(*args)})(),
        )
        r = client.post("/api/v1/seeding/cs/recalculate", json={"refresh": True}, headers=AUTH)
        assert r.status_code == 202
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["refresh"]["status"] == "IDLE"
        assert [s["gamer_tag"] for s in body["seeds"]] == ["Bee", "Ace"]
        assert app is not None
    with Session(project) as session:
        actions = session.scalars(select(SeedingAuditEntry.action)).all()
        assert "refresh_completed" in actions


def test_refresh_requires_token_and_is_single_flight(project):
    with client_for(project) as client:
        r = client.post("/api/v1/seeding/cs/recalculate", json={"refresh": True}, headers=AUTH)
        assert r.status_code == 422
    with Session(project) as session:
        p = session.scalar(select(SeedingProject))
        p.refresh_status, p.refresh_started_at = "RUNNING", datetime.now(UTC)
        session.commit()
    with client_for(project, token=SecretStr("t")) as client:
        r = client.post("/api/v1/seeding/cs/recalculate", json={"refresh": True}, headers=AUTH)
        assert r.status_code == 409
        assert (
            client.post("/api/v1/seeding/cs/recalculate", json={}, headers=AUTH).status_code == 422
        )


@pytest.mark.parametrize("approved", [None, "", "head", "9999"])
def test_runtime_migrate_requires_an_exact_known_revision(monkeypatch, approved):
    from app import runtime

    monkeypatch.delenv("DATABASE_CA_CERT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    if approved is None:
        monkeypatch.delenv("APPROVED_MIGRATION", raising=False)
    else:
        monkeypatch.setenv("APPROVED_MIGRATION", approved)
    monkeypatch.setattr("sys.argv", ["runtime", "migrate"])
    with pytest.raises(RuntimeError, match="APPROVED_MIGRATION"):
        runtime.main()


def test_cli_writes_in_production_need_explicit_flag(monkeypatch):
    from app.cli import seeding as cli
    from app.integrations.startgg.client import ImportFailure

    settings = Settings(
        _env_file=None, database_url="postgresql://u:p@localhost/x", environment="test"
    )
    production = settings.model_copy(update={"environment": "production"})
    monkeypatch.setattr(cli, "ALLOW_PRODUCTION", False)
    with pytest.raises(ImportFailure, match="production_requires_allow_production"):
        cli.engine_for(production, write=True)
    monkeypatch.setattr(cli, "ALLOW_PRODUCTION", True)
    cli.engine_for(production, write=True).dispose()


def test_method_choice_is_official_and_survives_recalculation(project):
    with client_for(project) as client:
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["method"] == "combined"
        assert {m["id"] for m in body["methods"]} == {
            "combined",
            "glicko2",
            "glicko1",
            "elo",
            "bradley_terry",
            "weighted_bt",
            "mixed",
            "points",
            "wilson",
        }
        first = body["seeds"][0]
        assert set(first["ranks"]) == {m["id"] for m in body["methods"]}
        assert first["reasons_by_method"]["elo"][1].startswith("Elo")
        r = client.post("/api/v1/seeding/cs/recalculate", json={"method": "elo"}, headers=AUTH)
        assert r.status_code == 200
        assert client.get("/api/v1/seeding/cs", headers=AUTH).json()["method"] == "elo"
        # A plain recalculation keeps the chosen method.
        client.post("/api/v1/seeding/cs/recalculate", json={}, headers=AUTH)
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["method"] == "elo"
        assert [s["ranks"]["elo"] for s in body["seeds"] if s["ranks"].get("elo")] == sorted(
            s["ranks"]["elo"] for s in body["seeds"] if s["ranks"].get("elo")
        )
        bad = client.post("/api/v1/seeding/cs/recalculate", json={"method": "x"}, headers=AUTH)
        assert bad.status_code == 422


def test_margin_shortcut_changes_only_the_margin(project):
    with client_for(project) as client:
        client.post("/api/v1/seeding/cs/recalculate", json={"method": "glicko2"}, headers=AUTH)
        r = client.post("/api/v1/seeding/cs/recalculate", json={"conservative_k": 1}, headers=AUTH)
        assert r.status_code == 200
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["method"] == "glicko2"  # the method stays
        assert body["run"]["parameters"]["conservative_k"] == 1
        seed = next(s for s in body["seeds"] if s["rating"] is not None)
        assert seed["conservative"] == pytest.approx(seed["rating"] - seed["rd"], abs=0.2)
        bad = client.post(
            "/api/v1/seeding/cs/recalculate", json={"conservative_k": 9}, headers=AUTH
        )
        assert bad.status_code == 422


@pytest.fixture
def ranking(db, monkeypatch):
    # These datasets use start.gg events that are not imported into the hub; the hub's
    # allowlist of ranked events (Mission 20) is covered in test_imports.
    monkeypatch.setattr(
        service,
        "ranked_events",
        lambda session: set(session.scalars(select(SeedingSet.startgg_event_id))),
    )
    with Session(db) as session:
        p = SeedingProject(
            slug="rk",
            name="Ranking PY",
            kind="ranking",
            country_code="PY",
            startgg_videogame_id="1386",
            event_date=EVENT,
            window_start=START,
            merges={},
            duplicates={},
        )
        session.add(p)
        session.commit()
    return db


def test_ranking_download_lists_every_player_and_rejects_overrides(ranking, monkeypatch):
    # Two tournaments: rankings ask for two (Mission 24).
    nodes = [
        node(i, players=(w, lo), event=7 + i % 2)
        for i, (w, lo) in enumerate([("1", "2"), ("1", "3"), ("2", "3")] * 6, 1)
    ]

    async def fake_country_sets(client, **kwargs):
        assert kwargs["country"] == "PY"
        return nodes, {"1": "Ace", "2": "Bee", "3": "Cid"}, []

    monkeypatch.setattr(startgg, "fetch_country_sets", fake_country_sets)
    import asyncio

    with Session(ranking) as session:
        project_id = session.scalar(select(SeedingProject.id))
    entrants, rows, _, _ = asyncio.run(service._download(ranking, project_id, None, START))
    assert [(e["startgg_player_id"], e["gamer_tag"]) for e in entrants] == [
        ("1", "Ace"),
        ("2", "Bee"),
        ("3", "Cid"),
    ]
    with Session(ranking) as session:
        p = session.get(SeedingProject, project_id)
        service.replace_dataset(session, p, entrants, rows, cutoff=EVENT)
        session.flush()
        run = service.recalculate(session, p, "test")
        rule = {k: run.parameters[k] for k in ("min_sets", "min_events", "active_days")}
        assert rule == {"min_sets": 0, "min_events": 2, "active_days": 183}
        session.commit()
    with client_for(ranking) as client:
        body = client.get("/api/v1/seeding/rk", headers=AUTH).json()
        assert body["kind"] == "ranking" and body["country_code"] == "PY"
        assert [s["gamer_tag"] for s in body["seeds"]] == ["Ace", "Bee", "Cid"]
        assert all(s["eligible"] for s in body["seeds"])  # all played both tournaments
        assert client.get("/api/v1/seeding?kind=ranking", headers=AUTH).json()[0]["slug"] == "rk"
        assert client.get("/api/v1/seeding?kind=seeding", headers=AUTH).json() == []
        r = client.put(
            "/api/v1/seeding/rk/overrides/3", json={"seed": 1, "reason": "no"}, headers=AUTH
        )
        assert r.status_code == 422


def test_create_projects_from_the_web(db, monkeypatch):
    from app.seeding import router as seeding_router

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def fake_event(client, path):
        assert path == "tournament/cs-1/event/ultimate-singles"
        return {"id": 99, "slug": path, "videogame": {"id": 1386}}

    monkeypatch.setattr(seeding_router, "StartGGClient", FakeClient)
    monkeypatch.setattr(startgg, "fetch_event", fake_event)
    period = {"window_start": "2025-11-14T00:00:00-03:00", "end": "2026-11-14T00:00:00-03:00"}
    with client_for(db) as client:
        assert client.get("/api/v1/seeding/session", headers=AUTH).json() == {
            "actor": "clave:Org script"
        }
        assert (
            client.post(
                "/api/v1/seeding", json={"kind": "ranking", "name": "Ranking PY", **period}
            ).status_code
            == 401
        )
        r = client.post(
            "/api/v1/seeding",
            json={"kind": "ranking", "name": "Ranking Paraguay 2026", "country": "py", **period},
            headers=AUTH,
        )
        assert r.status_code == 201 and r.json() == {
            "slug": "ranking-paraguay-2026",
            "kind": "ranking",
            "downloading": False,
        }
        again = client.post(
            "/api/v1/seeding",
            json={"kind": "ranking", "name": "Ranking Paraguay 2026", "country": "PY", **period},
            headers=AUTH,
        )
        assert again.status_code == 409
        bad = client.post(
            "/api/v1/seeding",
            json={
                "kind": "seeding",
                "name": "Otro",
                "event_url": "https://evil.example/x",
                **period,
            },
            headers=AUTH,
        )
        assert bad.status_code == 422
        ok = client.post(
            "/api/v1/seeding",
            json={
                "kind": "seeding",
                "name": "Center Stage",
                "event_url": "https://www.start.gg/tournament/cs-1/event/ultimate-singles/overview",
                **period,
            },
            headers=AUTH,
        )
        assert ok.status_code == 201 and ok.json()["slug"] == "center-stage"
        body = client.get("/api/v1/seeding/center-stage", headers=AUTH).json()
        assert body["kind"] == "seeding" and body["startgg_event_slug"].startswith(
            "tournament/cs-1"
        )
        assert (
            client.get("/api/v1/seeding?kind=ranking", headers=AUTH).json()[0]["country_code"]
            == "PY"
        )


def test_merges_and_duplicates_from_the_web(project):
    with client_for(project) as client:
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        # Fixture merges 9 -> 4 (Dot); undo and redo it through the API.
        assert client.delete("/api/v1/seeding/cs/merges/9", headers=AUTH).status_code == 200
        dot = next(
            s
            for s in client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
            if s["gamer_tag"] == "Dot"
        )
        assert dot["merged_sets"] == 0
        r = client.put(
            "/api/v1/seeding/cs/merges",
            json={"from_player_id": "9", "to_player_id": "4"},
            headers=AUTH,
        )
        assert r.status_code == 200
        dot = next(
            s
            for s in client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
            if s["gamer_tag"] == "Dot"
        )
        assert dot["merged_sets"] == 1
        # Two entrants are a duplicate entry, not a merge.
        r = client.put(
            "/api/v1/seeding/cs/merges",
            json={"from_player_id": "5", "to_player_id": "1"},
            headers=AUTH,
        )
        assert r.status_code == 422
        r = client.put(
            "/api/v1/seeding/cs/duplicates",
            json={"player_id": "5", "keep_player_id": "1"},
            headers=AUTH,
        )
        assert r.status_code == 200
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert "Eve" not in [s["gamer_tag"] for s in body["seeds"]]
        assert client.delete("/api/v1/seeding/cs/duplicates/5", headers=AUTH).status_code == 200
        actions = [e["action"] for e in client.get("/api/v1/seeding/cs/audit", headers=AUTH).json()]
        assert {"merge", "unmerge", "duplicate", "unduplicate"} <= set(actions)


def test_merge_candidates_match_tags_without_merging():
    from types import SimpleNamespace as NS

    project = NS(kind="seeding", merges={}, duplicates={})
    entrants = [NS(startgg_player_id="1", gamer_tag="Thebrother")]
    sets = [
        NS(p1_player_id="7", p1_tag="TB | TheBrother", p2_player_id="1", p2_tag="x", counted=True),
        NS(p1_player_id="8", p1_tag="Someone", p2_player_id="1", p2_tag="x", counted=True),
    ]
    found = service.merge_candidates(project, entrants, sets)
    assert [(c["source"], c["target"], c["counted_sets"]) for c in found] == [("7", "1", 1)]


START_OF = datetime(2023, 1, 1, tzinfo=UTC)
END_OF = datetime(2024, 12, 31, tzinfo=UTC)


def ranking_rows(imported_event_id):
    """Two sets: one from an imported hub event, one from an event outside the hub."""
    entrants = [
        dict(startgg_entrant_id="p100", startgg_player_id="100", gamer_tag="Ace"),
        dict(startgg_entrant_id="p101", startgg_player_id="101", gamer_tag="Bee"),
    ]
    rows = []
    for n, event in ((1, imported_event_id), (2, "elsewhere")):
        row = a_set(n, "100", "101", event=event)
        row.update(
            played_at=datetime(2023, 11, 14, tzinfo=UTC),
            tournament_name=("Imported" if event == imported_event_id else "Other"),
        )
        rows.append(row)
    return entrants, rows


def test_readers_only_see_published_projects_without_internals(project):
    with client_for(project) as client:
        assert client.get("/api/v1/seeding/cs").status_code == 404
        assert client.get("/api/v1/seeding").json() == []
        assert client.get("/api/v1/seeding/cs/export.csv").status_code == 401
        bad = {"Authorization": "Bearer " + "x" * 32}
        assert client.get("/api/v1/seeding/cs", headers=bad).status_code == 401
        assert client.put("/api/v1/seeding/cs/publish", json={"published": True}).status_code == 401
        r = client.put("/api/v1/seeding/cs/publish", json={"published": True}, headers=AUTH)
        assert r.json() == {"published": True}
        client.put(
            "/api/v1/seeding/cs/overrides/3", json={"seed": 1, "reason": "secreto"}, headers=AUTH
        )
        public = client.get("/api/v1/seeding/cs").json()
        assert public["public"] is True and public["published"] is True
        assert [s["gamer_tag"] for s in public["seeds"]][:2] == ["Cid", "Ace"]
        assert set(public["seeds"][0]) == {"seed", "gamer_tag", "mains", "prefix"}
        text = str(public)
        for hidden in ("secreto", "flags", "merges", "confidence", "rating", "override", "methods"):
            assert hidden not in text
        assert client.get("/api/v1/seeding").json()[0]["slug"] == "cs"
        full = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert full["public"] is False and full["seeds"][0]["override"]["reason"] == "secreto"
        actions = [e["action"] for e in client.get("/api/v1/seeding/cs/audit", headers=AUTH).json()]
        assert "publish" in actions


def test_public_ranking_shows_eligible_players_with_reasons(ranking, monkeypatch):
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        p.published = True
        entrants = [
            dict(startgg_entrant_id=f"p{i}", startgg_player_id=str(i), gamer_tag=t)
            for i, t in ((1, "Ace"), (2, "Bee"), (3, "Cid"))
        ]
        rows = [a_set(n, "1", "2", day=n % 50 + 1, event=f"e{n % 3}") for n in range(1, 13)]
        rows.append(a_set(99, "3", "1", day=3))  # Cid: one tournament, won his only set
        service.replace_dataset(session, p, entrants, rows, cutoff=EVENT)
        session.flush()
        service.recalculate(session, p, "test")
        session.commit()
    with client_for(ranking) as client:
        public = client.get("/api/v1/seeding/rk").json()
        assert [s["gamer_tag"] for s in public["seeds"]] == ["Ace", "Bee"]  # Cid: 1 tournament
        assert public["run"]["parameters"] == {"min_sets": 0, "min_events": 2, "active_days": 183}
        assert [(x["gamer_tag"], x["wins"], x["events"]) for x in public["pending"]] == [
            ("Cid", 1, 1)
        ]
        assert public["inactive"] == []
        first = public["seeds"][0]
        assert first["seed"] == 1 and first["wins"] == 12 and first["reasons"]
        assert public["method_label"].startswith("Combinado") and "flags" not in str(public)


def test_players_flagged_with_another_country_leave_the_ranking(ranking):
    """The hub measures the local scene: a guest of the Center Stage never enters the
    ranking nor its "close to entering" list, but local players keep the sets against them."""
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        p.published = True
        entrants = [
            dict(startgg_entrant_id=f"p{i}", startgg_player_id=str(i), gamer_tag=t)
            for i, t in ((1, "Ace"), (2, "Bee"), (3, "Gus"))
        ]
        rows = [a_set(n, "1", "2", day=n % 50 + 1, event=f"e{n % 3}") for n in range(1, 13)]
        # Gus beats Ace in two tournaments: enough to enter, unless he is a guest.
        rows += [a_set(90, "3", "1", day=3, event="e1"), a_set(91, "3", "1", day=4, event="e2")]
        service.replace_dataset(session, p, entrants, rows, cutoff=EVENT)
        session.flush()
        service.recalculate(session, p, "test")
        session.commit()
    with client_for(ranking) as client:
        before = client.get("/api/v1/seeding/rk").json()
        assert "Gus" in [s["gamer_tag"] for s in before["seeds"]]
        # A flag of another country recalculates the ranking at once.
        r = client.put("/api/v1/seeding/countries/3", json={"country": "ar"}, headers=AUTH)
        assert r.status_code == 200
        public = client.get("/api/v1/seeding/rk").json()
        assert [s["gamer_tag"] for s in public["seeds"]] == ["Ace", "Bee"]
        assert public["pending"] == [] and public["inactive"] == []
        ace = public["seeds"][0]
        assert (ace["wins"], ace["losses"]) == (12, 2)  # the sets against Gus still count
        gus = next(
            s
            for s in client.get("/api/v1/seeding/rk", headers=AUTH).json()["seeds"]
            if s["gamer_tag"] == "Gus"
        )
        assert gus["missing"] == ["foreign"] and "jugador de otro país" in gus["flags"]
        assert "otro país" in gus["reasons"][0]
        # A Paraguayan flag (or none) keeps him local.
        client.put("/api/v1/seeding/countries/3", json={"country": "py"}, headers=AUTH)
        again = client.get("/api/v1/seeding/rk").json()
        assert "Gus" in [s["gamer_tag"] for s in again["seeds"]]


def test_recent_mains_count_only_the_players_own_picks():
    def game(*picks):
        return {
            "selections": [
                {"entrant": {"participants": [{"player": {"id": pid}}]}, "character": {"name": c}}
                for pid, c in picks
            ]
        }

    nodes = [
        {"event": {"videogame": {"id": 1386}}, "games": [game((70916, "Min Min"), (2, "Mario"))]},
        {"event": {"videogame": {"id": 1386}}, "games": [game((70916, "Min Min"))] * 2},
        {"event": {"videogame": {"id": 1386}}, "games": [game((70916, "Palutena"))]},
        {"event": {"videogame": {"id": 33}}, "games": [game((70916, "Ryu"))]},  # other game
    ]
    assert startgg.mains_from_sets(nodes, "70916", "1386") == [
        {"character": "Min Min", "icon": None, "games": 3, "share": 75.0},
        {"character": "Palutena", "icon": None, "games": 1, "share": 25.0},
    ]


def test_seeding_rows_prefer_recent_startgg_mains(project):
    from app.seeding.models import SeedingEntrant

    with Session(project) as session:
        ace = session.scalar(select(SeedingEntrant).where(SeedingEntrant.startgg_player_id == "1"))
        ace.mains = [{"character": "Min Min", "icon": None, "games": 3, "share": 75.0}]
        session.commit()
    with client_for(project) as client:
        seeds = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        assert next(s for s in seeds if s["player_id"] == "1")["mains"][0]["character"] == "Min Min"
        assert next(s for s in seeds if s["player_id"] == "2")["mains"] == []
        ace_row = next(s for s in seeds if s["player_id"] == "1")
        assert ace_row["mains"][0]["costume"] == 1


def test_recalculate_can_drop_manual_moves(project):
    with client_for(project) as client:
        client.put(
            "/api/v1/seeding/cs/overrides/3", json={"seed": 1, "reason": "mano"}, headers=AUTH
        )
        r = client.post("/api/v1/seeding/cs/recalculate", json={}, headers=AUTH)
        assert r.status_code == 200
        assert (
            client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"][0]["gamer_tag"] == "Cid"
        )
        r = client.post(
            "/api/v1/seeding/cs/recalculate", json={"reset_overrides": True}, headers=AUTH
        )
        assert r.status_code == 200
        body = client.get("/api/v1/seeding/cs", headers=AUTH).json()
        assert body["seeds"][0]["gamer_tag"] == "Ace" and not any(
            s["override"] for s in body["seeds"]
        )
        actions = [e["action"] for e in client.get("/api/v1/seeding/cs/audit", headers=AUTH).json()]
        assert "reset_all" in actions
        methods = {m["id"] for m in body["methods"]}
        assert "glicko1" in methods and body["seeds"][0]["ranks"]["glicko1"] >= 1


def test_monthly_ranking_compares_with_the_month_before(ranking):
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        p.published = True
        entrants = [
            dict(startgg_entrant_id=f"p{i}", startgg_player_id=str(i), gamer_tag=t)
            for i, t in ((1, "Ace"), (2, "Bee"), (3, "Cid"))
        ]
        # January: Ace beats Bee twelve times. February: Cid shows up and beats both.
        rows = [a_set(n, "1", "2", day=5 + n, event=f"jan{n % 2}") for n in range(1, 13)]
        rows += [
            a_set(20 + n, "3", "1" if n % 2 else "2", day=40 + n, event=f"feb{n % 2}")
            for n in range(12)
        ]
        service.replace_dataset(session, p, entrants, rows, cutoff=EVENT)
        session.flush()
        service.recalculate(session, p, "test")
        session.commit()
    with client_for(ranking) as client:
        url = "/api/v1/seeding/rk/monthly"
        january = client.get(url, params={"month": "2026-01"}).json()
        assert [r["gamer_tag"] for r in january["rows"]] == ["Ace", "Bee"]
        assert january["min_events"] == 2 and january["label"] == "enero de 2026"
        february = client.get(url, params={"month": "2026-02"}).json()
        assert february["compared"] is True
        moves = {r["gamer_tag"]: (r["place"], r["change"], r["new"]) for r in february["rows"]}
        assert moves["Cid"] == (1, None, True)
        assert moves["Ace"][1] == -1  # 1st in January, 2nd now
        assert february["months"][-1] == "2026-05"  # up to the event date, June 1
        assert client.get(url, params={"month": "2027-01"}).status_code == 422
        assert client.get(url, params={"month": "2026-13"}).status_code == 422


def test_rankings_ask_for_tournaments_and_recent_activity():
    """Mission 24: sets punish whoever loses early; rankings count tournaments instead."""
    from app.seeding.engine import Parameters

    entrants = [
        dict(player_id=p, gamer_tag=t)
        for p, t in (("1", "Ace"), ("2", "Bee"), ("3", "Cid"), ("4", "Dot"))
    ]
    sets = [
        # Ace and Bee: two tournaments in May. Bee lost early both times (2 sets only).
        a_set(1, "1", "2", day=125, event="may1"),
        a_set(2, "1", "2", day=135, event="may2"),
        # Cid: 5-0 in a single tournament.
        *(a_set(10 + n, "3", "1", day=130, event="may3") for n in range(5)),
        # Dot: two tournaments, but the last one in January.
        a_set(20, "4", "2", day=5, event="jan1"),
        a_set(21, "4", "2", day=20, event="jan2"),
    ]
    params = Parameters(min_events=2, active_days=90)
    rows, _ = compute(
        entrants,
        sets,
        merges={},
        duplicates={},
        window_start=START,
        window_end=EVENT,
        parameters=params,
    )
    by = {r["gamer_tag"]: r for r in rows}
    assert by["Ace"]["eligible"] and by["Bee"]["eligible"]  # 2 sets, but 2 tournaments
    assert by["Cid"]["missing"] == ["events"]
    assert by["Cid"]["reasons"] == [
        "No entra en este cálculo: jugó 1 torneo presencial y hacen falta al menos 2."
    ]
    assert by["Dot"]["missing"] == ["inactive"]
    assert "sin torneos en 90 días" in by["Dot"]["flags"]


def test_rankings_from_before_the_tournament_rule_move_to_it(ranking):
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        run = SeedingRun(
            project_id=p.id,
            algorithm_version="old",
            parameters={"min_sets": 10, "method": "glicko2"},
            window_start=START,
            window_end=EVENT,
            actor="test",
            set_count=0,
            event_count=0,
            offline_event_count=0,
            player_count=0,
        )
        session.add(run)
        session.flush()
        p.current_run_id = run.id
        params = service.default_parameters(session, p)
        assert (params.min_sets, params.min_events, params.active_days) == (0, 2, 183)
        assert params.method == "glicko2"  # everything else is kept


def test_rankings_move_their_end_forward_when_downloading(ranking):
    """A ranking has no event: its period can grow with new data (an admin hit 26/10)."""
    later = EVENT + timedelta(days=150)
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        with pytest.raises(service.InvalidRequest, match="marcá 'Bajar datos nuevos"):
            service.recalculate(session, p, "Org", window_end=later)
    with pytest.raises(service.InvalidRequest, match="mañana"):
        service.claim_refresh(ranking, "rk", "Org", None, datetime.now(UTC) + timedelta(days=3))
    service.claim_refresh(ranking, "rk", "Org", None, later)
    with Session(ranking) as session:
        p = session.scalar(select(SeedingProject))
        assert service.utc(p.event_date) == later and p.refresh_status == "RUNNING"
        entry = session.scalars(
            select(SeedingAuditEntry).where(SeedingAuditEntry.action == "period_end")
        ).one()
        assert entry.details["after"] == later.isoformat()


def test_the_week_still_open_counts_for_glicko():
    """A month can end mid-week: that week's tournaments (SaN's 10 on Friday 30/10) count."""
    entrants = [dict(player_id="1", gamer_tag="Ace"), dict(player_id="2", gamer_tag="Bee")]
    early = [a_set(n, "1", "2", day=4 + n % 3, event="e1") for n in range(6)]
    # Monday 2026-01-12 opens a week; Bee wins all on Friday, the window ends on Sunday.
    late = [a_set(10 + n, "2", "1", day=15, event="e2") for n in range(6)]
    end = START + timedelta(days=17)

    def ratings(sets):
        rows, _ = compute(
            entrants,
            sets,
            merges={},
            duplicates={},
            window_start=START,
            window_end=end,
            parameters=Parameters(min_events=0, active_days=0),
        )
        return {r["gamer_tag"]: r["rating"] for r in rows}

    before, after = ratings(early), ratings(early + late)
    assert before["Ace"] > before["Bee"]
    assert after["Bee"] > before["Bee"] and after["Ace"] < before["Ace"]


def test_pools_swap_two_players_and_adopt_startgg_order(project, monkeypatch):
    from app.seeding import pools

    with client_for(project) as client:
        before = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        a, b = before[0], before[2]
        r = client.post(
            "/api/v1/seeding/cs/pools/swap",
            json={"a": a["player_id"], "b": b["player_id"]},
            headers=AUTH,
        )
        assert r.status_code == 200
        after = {
            s["player_id"]: s["seed"]
            for s in client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        }
        assert (after[a["player_id"]], after[b["player_id"]]) == (3, 1)
        assert after[before[1]["player_id"]] == 2  # nobody else moved
        same = {"a": a["player_id"], "b": a["player_id"]}
        assert (
            client.post("/api/v1/seeding/cs/pools/swap", json=same, headers=AUTH).status_code == 422
        )
        assert (
            client.post("/api/v1/seeding/cs/pools/swap", json={"a": "1", "b": "2"}).status_code
            == 401
        )

        order = [s["player_id"] for s in before][::-1]
        found = dict(
            phase="Pools",
            groups=[dict(id="g", name="1")],
            seeds=[
                dict(seed=i, group="g", pool_seed=i, player_id=p, tag=p)
                for i, p in enumerate(order, 1)
            ],
            pairs=[],
        )
        monkeypatch.setattr(pools, "read", lambda token, slug, fresh=False: found)
        r = client.post("/api/v1/seeding/cs/pools/adopt", headers=AUTH)
        assert r.json()["placed"] == len(order)
        seeds = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        assert [s["player_id"] for s in seeds] == order
        view = client.get("/api/v1/seeding/cs/pools", headers=AUTH).json()
        assert [p["player_id"] for p in view["pools"][0]["players"]] == order


def test_organizers_choose_costumes_from_the_image_editor(project):
    """By start.gg id, from the share image editor: it is the hub player's own choice."""
    from app.games.models import Character, Game
    from app.integrations.models import DataSource
    from app.players.models import ExternalIdentity, Player

    with Session(project) as s, s.begin():
        game = Game(slug="costume-editor", name="Ultimate")
        player = Player(tag="Ace")
        s.add_all([game, player])
        s.flush()
        s.add(Character(game_id=game.id, slug="min-min", name="Min Min"))
        origin = s.scalar(select(DataSource).where(DataSource.slug == "start-gg"))
        if origin is None:
            origin = DataSource(slug="start-gg", name="start.gg", base_url="https://start.gg")
            s.add(origin)
            s.flush()
        s.add(
            ExternalIdentity(
                player_id=player.id,
                data_source_id=origin.id,
                external_id="player:1",
                synced_at=datetime.now(UTC),
            )
        )
        player_id = player.id
    choice = {"character": "Min Min", "costume": 3}
    with client_for(project) as client:
        url = "/api/v1/seeding/costumes/1"
        assert client.put(url, json=choice).status_code == 401
        assert client.put(url, json=choice, headers=AUTH).json()["costume"] == 3
        bad = {"character": "Nadie", "costume": 3}
        assert client.put(url, json=bad, headers=AUTH).status_code == 422
        # Not in the hub yet: nothing to store it on.
        r = client.put("/api/v1/seeding/costumes/777", json=choice, headers=AUTH)
        assert r.status_code == 422 and "ficha en el hub" in r.json()["detail"]
    with Session(project) as s:
        assert s.get(Player, player_id).costumes == {"Min Min": 3}


def test_organizers_choose_a_players_flag_for_every_seeding(project):
    with client_for(project) as client:
        seeds = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"]
        first = seeds[0]
        assert first["country"] == first["main_circuit"] and not first["country_chosen"]
        url = f"/api/v1/seeding/countries/{first['player_id']}"
        assert client.put(url, json={"country": "ar"}).status_code == 401
        assert client.put(url, json={"country": "ARG"}, headers=AUTH).status_code == 422
        assert client.put(url, json={"country": "ar"}, headers=AUTH).json()["country"] == "AR"
        client.put(url, json={"country": "uy"}, headers=AUTH)
        again = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"][0]
        assert (again["country"], again["country_chosen"]) == ("UY", True)
        client.put(url, json={"country": None}, headers=AUTH)
        back = client.get("/api/v1/seeding/cs", headers=AUTH).json()["seeds"][0]
        assert (back["country"], back["country_chosen"]) == (first["main_circuit"], False)
