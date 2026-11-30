"""Seeding and ranking projects: dataset storage, calculation runs, overrides and audit."""

import asyncio
import csv
import io
import logging
import re
import threading
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.integrations.startgg.client import ImportFailure, StartGGClient
from app.players.mains import costumes_by_startgg_player, mains_by_startgg_player, with_costume
from app.rankings.policy import utc
from app.seeding import startgg
from app.seeding.engine import ALGORITHM, METHODS, Parameters, apply_overrides, compute
from app.seeding.models import (
    SeedingAuditEntry,
    SeedingEntrant,
    SeedingOverride,
    SeedingProject,
    SeedingResult,
    SeedingRun,
    SeedingSet,
)

STALE_REFRESH = timedelta(minutes=45)
log = logging.getLogger("app")


class ProjectNotFound(Exception):
    pass


class InvalidRequest(Exception):
    pass


class RefreshBusy(Exception):
    pass


RESERVED_SLUGS = {"session"}
EVENT_PATH = re.compile(r"tournament/[A-Za-z0-9-]{1,150}/event/[A-Za-z0-9-]{1,150}")


class SlugTaken(Exception):
    pass


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80]


def event_path(value):
    """start.gg event link or path -> 'tournament/<t>/event/<e>' (nothing else is accepted)."""
    match = EVENT_PATH.search(value or "")
    if not match or ("://" in value and not re.match(r"https://(www\.)?start\.gg/", value)):
        raise InvalidRequest(
            "Pega el link del evento de start.gg (…/tournament/<torneo>/event/<evento>)."
        )
    return match.group(0)


def create_project(
    session, actor, *, kind, name, slug, window_start, end, event=None, country=None
):
    """Create a seeding (needs the start.gg event dict) or a ranking (needs a country)."""
    slug = slugify(slug or name)
    if not slug or slug in RESERVED_SLUGS:
        raise InvalidRequest("Elige otro nombre corto (slug).")
    if session.scalar(select(SeedingProject.id).where(SeedingProject.slug == slug)):
        raise SlugTaken
    if utc(end) <= utc(window_start):
        raise InvalidRequest("El período debe terminar después de empezar.")
    common = dict(
        slug=slug,
        name=name.strip()[:200],
        window_start=window_start,
        event_date=end,
        merges={},
        duplicates={},
    )
    if kind == "seeding":
        project = SeedingProject(
            kind="seeding",
            startgg_event_id=str(event["id"]),
            startgg_event_slug=event.get("slug"),
            startgg_videogame_id=str((event.get("videogame") or {}).get("id") or "1386"),
            **common,
        )
    else:
        project = SeedingProject(
            kind="ranking",
            country_code=country.upper(),
            startgg_videogame_id="1386",
            published=True,
            **common,
        )
    session.add(project)
    session.flush()
    audit(
        session,
        project,
        "create",
        actor,
        kind=kind,
        startgg_event_id=project.startgg_event_id,
        country=project.country_code,
    )
    return project


def _entrant_ids(session, project):
    return set(
        session.scalars(
            select(SeedingEntrant.startgg_player_id).where(SeedingEntrant.project_id == project.id)
        )
    )


def _recalculate_if_loaded(session, project, actor):
    if project.current_run_id is not None and project.refresh_status != "RUNNING":
        session.flush()
        recalculate(session, project, actor)


def set_merge(session, project, source, target, actor):
    entrants = _entrant_ids(session, project)
    merges = dict(project.merges or {})
    if source == target:
        raise InvalidRequest("Un ID no se puede fusionar consigo mismo.")
    if target not in entrants:
        raise InvalidRequest("El ID de destino tiene que ser un jugador de la lista.")
    if target in merges or source in merges.values():
        raise InvalidRequest("No se pueden encadenar fusiones; fusiona directo al ID final.")
    if project.kind == "seeding" and source in entrants:
        raise InvalidRequest("Los dos son inscritos: márcalo como inscripción duplicada.")
    merges[source] = target
    project.merges = merges
    audit(session, project, "merge", actor, source=source, target=target)
    _recalculate_if_loaded(session, project, actor)


def clear_merge(session, project, source, actor):
    merges = dict(project.merges or {})
    if merges.pop(source, None) is None:
        raise InvalidRequest("Esa fusión no existe.")
    project.merges = merges
    audit(session, project, "unmerge", actor, source=source)
    _recalculate_if_loaded(session, project, actor)


def set_duplicate(session, project, player, keep, actor):
    if project.kind != "seeding":
        raise InvalidRequest("Las inscripciones duplicadas solo existen en un seeding.")
    entrants = _entrant_ids(session, project)
    if player == keep or player not in entrants or keep not in entrants:
        raise InvalidRequest("Elige dos inscritos distintos.")
    duplicates = dict(project.duplicates or {})
    if keep in duplicates:
        raise InvalidRequest("La inscripción que se conserva ya está marcada como duplicada.")
    duplicates[player] = keep
    project.duplicates = duplicates
    audit(session, project, "duplicate", actor, player=player, keep=keep)
    _recalculate_if_loaded(session, project, actor)


def clear_duplicate(session, project, player, actor):
    duplicates = dict(project.duplicates or {})
    if duplicates.pop(player, None) is None:
        raise InvalidRequest("Esa inscripción no está marcada como duplicada.")
    project.duplicates = duplicates
    audit(session, project, "unduplicate", actor, player=player)
    _recalculate_if_loaded(session, project, actor)


def _tag_key(name):
    tag = (name or "").split(" | ")[-1]
    tag = unicodedata.normalize("NFKD", tag).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", tag.lower())


def merge_candidates(project, entrants, sets, limit=40):
    """IDs whose tag matches a listed player's tag: likely the same person (never merged
    automatically, ADR-006). Seeding only looks at non-entrants; rankings at everyone."""
    by_key = {}
    for e in entrants:
        by_key.setdefault(_tag_key(e.gamer_tag), []).append(e)
    listed = {e.startgg_player_id for e in entrants}
    merges, duplicates = project.merges or {}, project.duplicates or {}
    seen = {}
    for s in sets:
        for pid, tag in ((s.p1_player_id, s.p1_tag), (s.p2_player_id, s.p2_tag)):
            if not pid or pid in merges or pid in duplicates:
                continue
            if project.kind == "seeding" and pid in listed:
                continue
            for target in by_key.get(_tag_key(tag), []):
                if target.startgg_player_id == pid or target.startgg_player_id in merges:
                    continue
                key = (pid, target.startgg_player_id)
                item = seen.setdefault(
                    key,
                    dict(
                        source=pid,
                        source_tag=tag,
                        target=target.startgg_player_id,
                        target_tag=target.gamer_tag,
                        sets=0,
                        counted_sets=0,
                    ),
                )
                item["sets"] += 1
                item["counted_sets"] += int(s.counted)
    ranked = sorted(seen.values(), key=lambda c: (-c["counted_sets"], -c["sets"], c["source"]))
    if project.kind == "ranking":
        # Each pair appears in both directions; keep the side with fewer sets as the source.
        counts = {}
        for s in sets:
            for pid in (s.p1_player_id, s.p2_player_id):
                counts[pid] = counts.get(pid, 0) + int(s.counted)
        unique = {}
        for c in ranked:
            pair = frozenset((c["source"], c["target"]))
            if pair not in unique:
                if counts.get(c["source"], 0) > counts.get(c["target"], 0):
                    c = dict(
                        c,
                        source=c["target"],
                        source_tag=c["target_tag"],
                        target=c["source"],
                        target_tag=c["source_tag"],
                    )
                unique[pair] = c
        ranked = list(unique.values())
    return ranked[:limit]


def project_by_slug(session, slug, *, lock=False):
    query = select(SeedingProject).where(SeedingProject.slug == slug)
    project = session.scalar(query.with_for_update() if lock else query)
    if project is None:
        raise ProjectNotFound
    return project


def audit(session, project, action, actor, **details):
    session.add(
        SeedingAuditEntry(project_id=project.id, action=action, actor=actor, details=details)
    )


def _columns(model, row):
    return {c.name: row[c.name] for c in model.__table__.columns if c.name in row}


def replace_dataset(session, project, entrants, sets, *, cutoff):
    session.execute(delete(SeedingSet).where(SeedingSet.project_id == project.id))
    session.execute(delete(SeedingEntrant).where(SeedingEntrant.project_id == project.id))
    session.flush()
    session.add_all(
        SeedingEntrant(project_id=project.id, **_columns(SeedingEntrant, e)) for e in entrants
    )
    session.add_all(SeedingSet(project_id=project.id, **_columns(SeedingSet, s)) for s in sets)
    project.data_cutoff = cutoff


# Mission 24: two offline tournaments in the period, one of them in the last six months.
RANKING_RULES = dict(min_sets=0, min_events=2, active_days=183)


def default_parameters(session, project):
    """The last run's parameters (so a refresh keeps the chosen method), else kind defaults."""
    if project.current_run_id is not None:
        run = session.get(SeedingRun, project.current_run_id)
        try:
            params = Parameters.model_validate(run.parameters)
        except ValidationError:
            params = None  # Runs from an older algorithm version.
        if params is not None:
            # Rankings calculated before Mission 24 asked for 10 sets: move them to the
            # tournaments and activity rule, keeping everything else.
            if project.kind == "ranking" and "min_events" not in (run.parameters or {}):
                params = params.model_copy(update=RANKING_RULES)
            return params
    return Parameters(**RANKING_RULES) if project.kind == "ranking" else Parameters()


def recalculate(
    session,
    project,
    actor,
    *,
    window_start=None,
    window_end=None,
    parameters=None,
    method=None,
    conservative_k=None,
):
    start = utc(window_start) if window_start else utc(project.window_start)
    end = utc(window_end) if window_end else utc(project.event_date)
    if start < utc(project.window_start):
        raise InvalidRequest(
            "La fecha desde es anterior a los datos descargados: activa 'bajar datos nuevos'."
        )
    if end <= start:
        raise InvalidRequest("La ventana debe terminar después de empezar.")
    if end > utc(project.event_date):
        if project.kind == "ranking":
            raise InvalidRequest(
                f"Los datos descargados llegan hasta el {local_day(project.event_date)}: "
                "para incluir fechas posteriores marcá 'Bajar datos nuevos de start.gg'."
            )
        raise InvalidRequest("La ventana no puede terminar después del evento.")
    params = parameters or default_parameters(session, project)
    if method is not None:
        params = params.model_copy(update={"method": method})
    if conservative_k is not None:
        params = params.model_copy(update={"conservative_k": conservative_k})
    entrants = [
        dict(player_id=e.startgg_player_id, gamer_tag=e.gamer_tag)
        for e in session.scalars(
            select(SeedingEntrant).where(SeedingEntrant.project_id == project.id)
        )
    ]
    if not entrants:
        raise InvalidRequest("El proyecto no tiene inscritos cargados.")
    sets = [
        {c.name: getattr(s, c.name) for c in SeedingSet.__table__.columns}
        for s in session.scalars(select(SeedingSet).where(SeedingSet.project_id == project.id))
    ]
    foreign = set()
    if project.kind == "ranking":
        allowed = ranked_events(session)
        sets = [s for s in sets if s["startgg_event_id"] in allowed]
        foreign = foreign_players(session, project.country_code)
    rows, summary = compute(
        entrants,
        sets,
        merges=project.merges or {},
        duplicates=project.duplicates or {},
        window_start=start,
        window_end=end,
        parameters=params,
        foreign=foreign,
    )
    run = SeedingRun(
        project_id=project.id,
        algorithm_version=ALGORITHM,
        parameters=params.model_dump(),
        window_start=start,
        window_end=end,
        data_cutoff=project.data_cutoff,
        actor=actor,
        set_count=summary["set_count"],
        event_count=summary["event_count"],
        offline_event_count=summary["offline_event_count"],
        player_count=summary["player_count"],
    )
    session.add(run)
    session.flush()
    keep = {"player_id", "gamer_tag", "seed_algorithm", "reasons", "flags"}
    session.add_all(
        SeedingResult(
            run_id=run.id,
            startgg_player_id=r["player_id"],
            gamer_tag=r["gamer_tag"],
            seed_algorithm=r["seed_algorithm"],
            reasons=r["reasons"],
            flags=r["flags"],
            metrics={k: v for k, v in r.items() if k not in keep},
        )
        for r in rows
    )
    project.current_run_id = run.id
    audit(
        session,
        project,
        "recalculate",
        actor,
        run_id=str(run.id),
        window_start=start.isoformat(),
        window_end=end.isoformat(),
        sets=summary["set_count"],
        method=params.method,
    )
    return run


def evaluate(session, project, *, window_start=None, window_end=None, test_from=None):
    """Backtest of the head-to-head methods over the project's sets (nothing is stored)."""
    from app.seeding.evaluation import backtest, default_test_from, games_from

    start = utc(window_start) if window_start else utc(project.window_start)
    end = utc(window_end) if window_end else utc(project.event_date)
    if end <= start:
        raise InvalidRequest("La ventana debe terminar después de empezar.")
    sets = [
        {c.name: getattr(s, c.name) for c in SeedingSet.__table__.columns}
        for s in session.scalars(select(SeedingSet).where(SeedingSet.project_id == project.id))
    ]
    if project.kind == "ranking":
        allowed = ranked_events(session)
        sets = [s for s in sets if s["startgg_event_id"] in allowed]
    games = games_from(
        sets,
        merges=project.merges or {},
        duplicates=project.duplicates or {},
        window_start=start,
        window_end=end,
    )
    test_from = utc(test_from) if test_from else default_test_from(start, end)
    result = backtest(games, default_parameters(session, project), test_from=test_from)
    return dict(
        window_start=start.isoformat(),
        window_end=end.isoformat(),
        test_from=test_from.isoformat(),
        **result,
    )


def ranked_events(session):
    """start.gg event ids that feed rankings (Mission 20): only hub events that are their
    tournament's main bracket, in tournaments an organizer left checked for rankings."""
    from app.competitions.models import Event, Tournament
    from app.competitions.roles import event_roles
    from app.integrations.models import ExternalMapping

    main = {e for e, is_main in event_roles(session).items() if is_main}
    return {
        external
        for external, event in session.execute(
            select(ExternalMapping.external_id, Event.id)
            .join(Event, Event.id == ExternalMapping.event_id)
            .join(Tournament, Tournament.id == Event.tournament_id)
            .where(ExternalMapping.entity_type == "event", Tournament.counts_for_ranking.is_(True))
        )
        if event in main
    }


def excluded_tournaments(session, sets):
    """Brackets in this dataset that do not count: unchecked tournaments, secondary events
    (amateur, ladder…) and tournaments never imported into the hub."""
    from app.competitions.models import Event, Tournament
    from app.integrations.models import ExternalMapping

    allowed = ranked_events(session)
    # Secondary brackets of checked tournaments are named with their event.
    secondary = {
        external: name
        for external, name, counts in session.execute(
            select(ExternalMapping.external_id, Event.name, Tournament.counts_for_ranking)
            .join(Event, Event.id == ExternalMapping.event_id)
            .join(Tournament, Tournament.id == Event.tournament_id)
            .where(ExternalMapping.entity_type == "event")
        )
        if counts
    }
    found = set()
    for s in sets:
        if s.counted and s.startgg_event_id not in allowed:
            event = secondary.get(s.startgg_event_id)
            found.add(
                s.tournament_name
                if event is None or event == s.tournament_name
                else f"{s.tournament_name} · {event}"
            )
    return sorted(found)


def _overrides(session, project):
    return [
        dict(
            player_id=o.startgg_player_id,
            seed=o.seed,
            reason=o.reason,
            actor=o.actor,
            updated_at=o.updated_at.isoformat() if o.updated_at else None,
        )
        for o in session.scalars(
            select(SeedingOverride).where(SeedingOverride.project_id == project.id)
        )
    ]


def final_seeding(session, project):
    if project.current_run_id is None:
        return None, []
    run = session.get(SeedingRun, project.current_run_id)
    results = session.scalars(
        select(SeedingResult)
        .where(SeedingResult.run_id == run.id)
        .order_by(SeedingResult.seed_algorithm)
    )
    rows = [
        dict(
            r.metrics,
            player_id=r.startgg_player_id,
            gamer_tag=r.gamer_tag,
            seed_algorithm=r.seed_algorithm,
            reasons=r.reasons,
            flags=r.flags,
        )
        for r in results
    ]
    mains = mains_by_startgg_player(session, [r["player_id"] for r in rows])
    # Seeding entrants carry their recent picks from start.gg (foreign players included);
    # otherwise use what the hub's imported tournaments say.
    recent = dict(
        session.execute(
            select(SeedingEntrant.startgg_player_id, SeedingEntrant.mains).where(
                SeedingEntrant.project_id == project.id, SeedingEntrant.mains.is_not(None)
            )
        ).all()
    )
    costumes = costumes_by_startgg_player(session, [r["player_id"] for r in rows])
    for r in rows:
        picks = recent.get(r["player_id"]) or mains.get(r["player_id"], [])
        r["mains"] = with_costume([dict(m) for m in picks[:2]], costumes.get(r["player_id"]))
    return run, apply_overrides(rows, _overrides(session, project))


def set_override(session, project, player_id, seed, reason, actor):
    if project.kind == "ranking":
        raise InvalidRequest("Los rankings no admiten ajustes manuales: salen solo del cálculo.")
    run, rows = final_seeding(session, project)
    if not any(r["player_id"] == player_id for r in rows):
        raise InvalidRequest("Ese jugador no está en el seeding actual.")
    if seed > len(rows):
        raise InvalidRequest(f"El seed debe estar entre 1 y {len(rows)}.")
    current = session.scalar(
        select(SeedingOverride).where(
            SeedingOverride.project_id == project.id, SeedingOverride.startgg_player_id == player_id
        )
    )
    before = next(r["seed"] for r in rows if r["player_id"] == player_id)
    if current is None:
        session.add(
            SeedingOverride(
                project_id=project.id,
                startgg_player_id=player_id,
                seed=seed,
                reason=reason,
                actor=actor,
            )
        )
    else:
        current.seed, current.reason, current.actor = seed, reason, actor
    audit(
        session,
        project,
        "move",
        actor,
        player_id=player_id,
        from_seed=before,
        to_seed=seed,
        reason=reason,
    )


def clear_override(session, project, player_id, actor):
    found = session.execute(
        delete(SeedingOverride).where(
            SeedingOverride.project_id == project.id, SeedingOverride.startgg_player_id == player_id
        )
    )
    if found.rowcount:
        audit(session, project, "reset", actor, player_id=player_id)
    return bool(found.rowcount)


def view(session, project):
    run, rows = final_seeding(session, project)
    # Approved team prefixes and flags for organizers too (their share images show them).
    _public_prefixes(session, rows, rows)
    with_countries(session, rows)
    sets = session.scalars(select(SeedingSet).where(SeedingSet.project_id == project.id)).all()
    entrants = session.scalars(
        select(SeedingEntrant).where(SeedingEntrant.project_id == project.id)
    ).all()
    tags = {e.startgg_player_id: e.gamer_tag for e in entrants}
    classifications = {}
    for s in sets:
        classifications[s.classification] = classifications.get(s.classification, 0) + 1
    return dict(
        slug=project.slug,
        name=project.name,
        kind=project.kind,
        published=project.published,
        public=False,
        country_code=project.country_code,
        method=(run.parameters or {}).get("method", "combined") if run else None,
        methods=[dict(id=k, **v) for k, v in METHODS.items()],
        startgg_event_slug=project.startgg_event_slug,
        event_date=project.event_date,
        window_start=project.window_start,
        data_cutoff=project.data_cutoff,
        refresh=dict(
            status=project.refresh_status,
            started_at=project.refresh_started_at,
            progress=project.refresh_progress,
            error=project.refresh_error,
        ),
        dataset=dict(
            entrants=len(entrants),
            sets=len(sets),
            counted_sets=sum(s.counted for s in sets),
            events=len({s.startgg_event_id for s in sets}),
            offline_events=len({s.startgg_event_id for s in sets if not s.online}),
            classifications=classifications,
        ),
        merges=[
            dict(from_player_id=k, to_player_id=v, tag=tags.get(v))
            for k, v in (project.merges or {}).items()
        ],
        merge_candidates=merge_candidates(project, entrants, sets),
        excluded_tournaments=excluded_tournaments(session, sets)
        if project.kind == "ranking"
        else [],
        duplicates=[
            dict(player_id=k, kept_player_id=v, tag=tags.get(v))
            for k, v in (project.duplicates or {}).items()
        ],
        run=None
        if run is None
        else dict(
            id=run.id,
            created_at=run.created_at,
            actor=run.actor,
            algorithm_version=run.algorithm_version,
            parameters=run.parameters,
            window_start=run.window_start,
            window_end=run.window_end,
            data_cutoff=run.data_cutoff,
            set_count=run.set_count,
            event_count=run.event_count,
            offline_event_count=run.offline_event_count,
            player_count=run.player_count,
        ),
        seeds=rows,
    )


def audit_log(session, project, limit=100):
    entries = session.scalars(
        select(SeedingAuditEntry)
        .where(SeedingAuditEntry.project_id == project.id)
        .order_by(SeedingAuditEntry.created_at.desc())
        .limit(limit)
    )
    return [
        dict(at=e.created_at, action=e.action, actor=e.actor, details=e.details) for e in entries
    ]


EXPORT_FIELDS = [
    "seed",
    "seed_algorithm",
    "gamer_tag",
    "startgg_player_id",
    "manual",
    "manual_reason",
    "main_circuit",
    "confidence",
    "rating",
    "rd",
    "conservative",
    "placement_score",
    "elo",
    "bradley_terry",
    "weighted_bt",
    "mixed",
    "mixed_h2h",
    "mixed_placements",
    "points",
    "win_rate",
    "wilson",
    "wins",
    "losses",
    "sets",
    "offline_sets",
    "last_event",
    "flags",
    "reasons",
]


def export_csv(session, project):
    _, rows = final_seeding(session, project)
    if project.kind == "ranking":
        rows = [r for r in rows if r.get("eligible", True)]
    out = io.StringIO()
    writer = csv.DictWriter(out, EXPORT_FIELDS)
    writer.writeheader()
    for r in rows:
        o = r["override"]
        writer.writerow(
            dict(
                seed=r["seed"],
                seed_algorithm=r["seed_algorithm"],
                gamer_tag=r["gamer_tag"],
                startgg_player_id=r["player_id"],
                manual="sí" if o else "",
                manual_reason=o["reason"] if o else "",
                main_circuit=r.get("main_circuit") or "",
                confidence=r.get("confidence") or "",
                rating=r.get("rating"),
                rd=r.get("rd"),
                conservative=r.get("conservative"),
                placement_score=r.get("placement_score"),
                elo=r.get("elo"),
                bradley_terry=r.get("bradley_terry"),
                weighted_bt=r.get("weighted_bt"),
                mixed=r.get("mixed"),
                mixed_h2h=r.get("mixed_h2h"),
                mixed_placements=r.get("mixed_placements"),
                points=r.get("points"),
                win_rate=r.get("win_rate"),
                wilson=r.get("wilson"),
                wins=r.get("wins"),
                losses=r.get("losses"),
                sets=r.get("sets"),
                offline_sets=r.get("offline_sets"),
                last_event=r.get("last_event") or "",
                flags="; ".join(r["flags"]),
                reasons=" ".join(r["reasons"]),
            )
        )
    return "﻿" + out.getvalue()


# ---------------------------------------------------------------- start.gg refresh


def local_day(value):
    return utc(value).astimezone(ASUNCION).strftime("%d/%m/%Y")


def claim_refresh(engine, slug, actor, window_start, window_end=None):
    with Session(engine) as session:
        project = project_by_slug(session, slug, lock=True)
        now = datetime.now(UTC)
        if (
            project.refresh_status == "RUNNING"
            and project.refresh_started_at
            and now - utc(project.refresh_started_at) < STALE_REFRESH
        ):
            raise RefreshBusy
        start = utc(window_start) if window_start else utc(project.window_start)
        if window_end and project.kind == "ranking":
            # A ranking has no event: downloading new data can move its end forward
            # (or back), up to tomorrow.
            end = utc(window_end)
            if end > now + timedelta(days=1):
                raise InvalidRequest("La fecha hasta no puede pasar de mañana.")
            if end <= start:
                raise InvalidRequest("La fecha hasta debe ser posterior a la fecha desde.")
            if end != utc(project.event_date):
                audit(
                    session,
                    project,
                    "period_end",
                    actor,
                    before=utc(project.event_date).isoformat(),
                    after=end.isoformat(),
                )
                project.event_date = end
        if start >= utc(project.event_date):
            raise InvalidRequest("La fecha desde debe ser anterior al evento.")
        project.refresh_status, project.refresh_started_at = "RUNNING", now
        project.refresh_progress, project.refresh_error = (
            dict(step="inscritos", done=0, total=None),
            None,
        )
        audit(session, project, "refresh_started", actor, window_start=start.isoformat())
        session.commit()
        return project.id, start


def _progress(engine, project_id, **values):
    with Session(engine) as session:
        session.execute(
            update(SeedingProject)
            .where(SeedingProject.id == project_id)
            .values(refresh_progress=values)
        )
        session.commit()


async def _download(engine, project_id, client, start):
    with Session(engine) as session:
        project = session.get(SeedingProject, project_id)
        kind, country = project.kind, project.country_code
        event_id, videogame, event_date = (
            project.startgg_event_id,
            project.startgg_videogame_id,
            project.event_date,
        )
    end = utc(event_date)
    if kind == "ranking":
        nodes, tags, _events = await startgg.fetch_country_sets(
            client,
            country=country,
            videogame_id=videogame,
            start=start,
            end=end,
            progress=lambda i, n: _progress(engine, project_id, step="torneos", done=i, total=n),
        )
    else:
        entrants = await startgg.fetch_entrants(client, event_id)
        nodes = []
        for i, entrant in enumerate(entrants):
            _progress(engine, project_id, step="sets", done=i, total=len(entrants))
            nodes += await startgg.fetch_player_sets(client, entrant["startgg_player_id"], start)
        for i, entrant in enumerate(entrants):
            _progress(engine, project_id, step="personajes", done=i, total=len(entrants))
            try:
                entrant["mains"] = await startgg.fetch_player_mains(
                    client, entrant["startgg_player_id"], videogame
                )
            except ImportFailure:
                entrant["mains"] = None  # Cosmetic: never fail the refresh for icons.
    cutoff = datetime.now(UTC)
    rows, excluded = startgg.normalize(
        nodes,
        videogame_id=videogame,
        own_event_id=event_id,
        start=start,
        end=min(cutoff, end),
    )
    if kind == "ranking":
        # The circuit's players are everyone with at least one counted set.
        players = sorted(
            {s[k] for s in rows if s["counted"] for k in ("p1_player_id", "p2_player_id") if s[k]}
        )
        entrants = [
            dict(
                startgg_entrant_id=f"p{pid}",
                startgg_player_id=pid,
                gamer_tag=(tags.get(pid) or pid)[:120],
            )
            for pid in players
        ]
    return entrants, rows, excluded, cutoff


def run_refresh(engine, project_id, token, actor, start, method=None):
    async def main():
        async with StartGGClient(token, interval=0.9) as client:
            return await _download(engine, project_id, client, start)

    try:
        entrants, rows, excluded, cutoff = asyncio.run(main())
        with Session(engine) as session:
            project = session.get(SeedingProject, project_id, with_for_update=True)
            replace_dataset(session, project, entrants, rows, cutoff=cutoff)
            project.window_start = start
            session.flush()
            run = recalculate(session, project, actor, method=method)
            project.refresh_status, project.refresh_progress = "IDLE", None
            audit(
                session,
                project,
                "refresh_completed",
                actor,
                entrants=len(entrants),
                sets=len(rows),
                excluded=excluded,
                run_id=str(run.id),
            )
            session.commit()
    except Exception as exc:
        code = str(exc) if isinstance(exc, ImportFailure) else type(exc).__name__
        log.error("Seeding refresh failed: %s", code)
        with Session(engine) as session:
            project = session.get(SeedingProject, project_id)
            project.refresh_status, project.refresh_error = "FAILED", code[:80]
            audit(session, project, "refresh_failed", actor, error=code[:80])
            session.commit()


def start_refresh(
    engine, slug, actor, token, window_start=None, *, window_end=None, method=None, runner=None
):
    if token is None or not token.get_secret_value().strip():
        raise InvalidRequest("La API no tiene STARTGG_API_TOKEN configurado.")
    project_id, start = claim_refresh(engine, slug, actor, window_start, window_end)
    args = (engine, project_id, token, actor, start, method)
    if runner is not None:
        runner(*args)
    else:
        threading.Thread(target=run_refresh, args=args, daemon=True, name="seeding-refresh").start()


def set_published(session, project, published, actor):
    project.published = published
    audit(session, project, "publish" if published else "unpublish", actor)
    from app.achievements import runner

    runner.mark_dirty("ranking")


PUBLIC_ROW = {
    "seeding": ("seed", "gamer_tag", "mains"),
    "ranking": ("seed", "gamer_tag", "mains", "wins", "losses", "sets", "last_event"),
}


def with_countries(session, rows):
    """Each row's flag: the one organizers chose, else the circuit where the player
    competes most when it is a country (Mission 32)."""
    from app.seeding.models import PlayerCountry

    chosen = dict(
        session.execute(
            select(PlayerCountry.startgg_player_id, PlayerCountry.country).where(
                PlayerCountry.startgg_player_id.in_([r["player_id"] for r in rows])
            )
        ).all()
    )
    for r in rows:
        circuit = r.get("main_circuit")
        own = circuit if circuit and len(circuit) == 2 else None
        r["country"] = chosen.get(r["player_id"]) or own
        r["country_chosen"] = r["player_id"] in chosen
    return rows


def foreign_players(session, home):
    """start.gg ids whose flag, chosen by organizers, is a country other than `home`.

    The hub is for the local scene: these players stay out of rankings, the player of the
    month and achievements (their sets still count for the rest). No flag means local.
    """
    from app.seeding.models import PlayerCountry

    return {
        pid
        for pid, country in session.execute(
            select(PlayerCountry.startgg_player_id, PlayerCountry.country)
        )
        if country != (home or "").upper()
    }


def country_roster(session, *, q="", tournament_id=None, show="all", page=1, page_size=50):
    """Every hub player with a start.gg id and their flag, for organizers to set countries
    in one place (ADR-024). Newest activity first.

    `show`: "all", "foreign" (a flag of another country), "chosen" (any flag chosen) or
    "unset". Each row carries the country typed in their start.gg profile, if a seeding
    ever read it, as a hint.
    """
    from collections import Counter

    from app.competitions.models import Tournament, TournamentParticipant
    from app.core.config import get_settings
    from app.players.models import ExternalIdentity, Player
    from app.seeding.models import PlayerCountry

    home = get_settings().startgg_sync_country
    identities = {
        player_id: external.removeprefix("player:")
        for player_id, external in session.execute(
            select(ExternalIdentity.player_id, ExternalIdentity.external_id).where(
                ExternalIdentity.external_id.like("player:%")
            )
        )
    }
    activity = {}
    in_tournament = set()
    for player_id, tid, starts in session.execute(
        select(TournamentParticipant.player_id, Tournament.id, Tournament.starts_at)
        .join(Tournament, Tournament.id == TournamentParticipant.tournament_id)
        .where(Tournament.published.is_(True))
    ):
        count, last = activity.get(player_id, (0, None))
        activity[player_id] = (count + 1, max(filter(None, (last, starts)), default=None))
        if tournament_id is not None and tid == tournament_id:
            in_tournament.add(player_id)
    flags = dict(
        session.execute(select(PlayerCountry.startgg_player_id, PlayerCountry.country)).all()
    )
    hints = defaultdict(Counter)
    for pid, country in session.execute(
        select(SeedingEntrant.startgg_player_id, SeedingEntrant.profile_country).where(
            SeedingEntrant.profile_country.is_not(None)
        )
    ):
        hints[pid][country] += 1
    needle = q.strip().lower()
    rows = []
    for player_id, tag in session.execute(select(Player.id, Player.tag)):
        startgg_id = identities.get(player_id)
        if startgg_id is None or player_id not in activity:
            continue
        if tournament_id is not None and player_id not in in_tournament:
            continue
        if needle and needle not in (tag or "").lower():
            continue
        country = flags.get(startgg_id)
        if show == "foreign" and not (country and country != home):
            continue
        if show == "chosen" and not country:
            continue
        if show == "unset" and country:
            continue
        count, last = activity[player_id]
        rows.append(
            dict(
                player_id=str(player_id),
                startgg_player_id=startgg_id,
                tag=tag,
                country=country,
                foreign=bool(country and country != home),
                profile_country=hints[startgg_id].most_common(1)[0][0]
                if hints[startgg_id]
                else None,
                tournaments=count,
                last_tournament=last.isoformat() if last else None,
            )
        )
    rows.sort(key=lambda r: (r["last_tournament"] or "", r["tournaments"]), reverse=True)
    total = len(rows)
    start = (page - 1) * page_size
    return dict(
        items=rows[start : start + page_size],
        total=total,
        page=page,
        page_size=page_size,
        home=home,
        foreign=sum(1 for r in rows if r["foreign"]),
    )


def set_country(session, player_id, country, actor):
    """Choose (or with None, forget) the flag of a start.gg player.

    Rankings whose country that moves the player in or out of are recalculated at once.
    Returns whether the player moved in or out of the hub's own country: then the caller
    must refresh the statistics (player of the month, achievements).
    """
    from app.core.config import get_settings
    from app.seeding.models import PlayerCountry, SeedingProject

    def outside(flag, home):
        return flag is not None and flag != home

    found = session.get(PlayerCountry, player_id)
    before = found.country if found else None
    if country is None:
        if found:
            session.delete(found)
    elif found is None:
        session.add(PlayerCountry(startgg_player_id=player_id, country=country, actor=actor))
    else:
        found.country, found.actor = country, actor
        found.updated_at = datetime.now(UTC)
    session.flush()
    for project in session.scalars(
        select(SeedingProject).where(
            SeedingProject.kind == "ranking",
            SeedingProject.current_run_id.is_not(None),
            SeedingProject.refresh_status != "RUNNING",
        )
    ):
        home = project.country_code
        if outside(before, home) != outside(country, home):
            recalculate(session, project, actor)
    home = get_settings().startgg_sync_country
    return outside(before, home) != outside(country, home)


def _public_prefixes(session, rows, seeds):
    """Approved team prefix of each row (Mission 22), matched by start.gg player id."""
    from app.players.models import ExternalIdentity
    from app.teams import service as teams

    keys = {f"player:{r['player_id']}": i for i, r in enumerate(rows)}
    hub = dict(
        session.execute(
            select(ExternalIdentity.external_id, ExternalIdentity.player_id).where(
                ExternalIdentity.external_id.in_(list(keys))
            )
        ).all()
    )
    shown = teams.display(session, set(hub.values())) if hub else {}
    for key, i in keys.items():
        seeds[i]["prefix"] = (shown.get(hub.get(key)) or {}).get("prefix")


def public_view(session, project):
    """What a reader sees: the official order, mains and (rankings) the official reasons."""
    full = view(session, project)
    run = full["run"]
    method = full["method"]
    rows = full["seeds"]
    outside = []
    if project.kind == "ranking":
        outside = [r for r in rows if not r.get("eligible", True)]
        rows = [r for r in rows if r.get("eligible", True)]
    seeds = []
    for place, r in enumerate(rows, 1):
        item = {k: r.get(k) for k in PUBLIC_ROW[project.kind]}
        if project.kind == "ranking":
            item["seed"] = place
            item["score"] = (r.get("scores") or {}).get(method)
            item["reasons"] = (r.get("reasons_by_method") or {}).get(method, r.get("reasons"))
        seeds.append(item)
    _public_prefixes(session, rows, seeds)
    label = next((m["label"] for m in full["methods"] if m["id"] == method), method)
    return dict(
        slug=full["slug"],
        name=full["name"],
        kind=full["kind"],
        country_code=full["country_code"],
        published=project.published,
        public=True,
        method=method,
        method_label=label,
        startgg_event_slug=full["startgg_event_slug"],
        event_date=full["event_date"],
        window_start=full["window_start"],
        data_cutoff=full["data_cutoff"],
        run=None
        if run is None
        else dict(
            window_start=run["window_start"],
            window_end=run["window_end"],
            set_count=run["set_count"],
            event_count=run["event_count"],
            parameters={
                key: (run["parameters"] or {}).get(key, 0)
                for key in ("min_sets", "min_events", "active_days")
            },
        ),
        seeds=seeds,
        **(_outside_lists(session, outside) if project.kind == "ranking" else {}),
    )


def _outside_lists(session, rows):
    """Mission 24: who is close to entering the ranking and who left it for inactivity.

    `pending`: players short only of tournaments who won more sets than they lost (one great
    tournament is not enough to be placed, but they should know what they lack).
    `inactive`: players who meet everything but recent activity.
    """

    def item(r):
        return dict(
            gamer_tag=r["gamer_tag"],
            wins=r["wins"],
            losses=r["losses"],
            events=r["offline_events"],
            last_event=r["last_event"],
            mains=r.get("mains") or [],
        )

    pending = [r for r in rows if r.get("missing") == ["events"] and r["wins"] > r["losses"]]
    pending.sort(key=lambda r: (-(r["wins"] - r["losses"]), -r["wins"], r["gamer_tag"].lower()))
    inactive = [r for r in rows if r.get("missing") == ["inactive"]]
    inactive.sort(key=lambda r: (r["last_event"] or "", r["gamer_tag"].lower()), reverse=True)
    result = {}
    for key, chosen in (("pending", pending[:12]), ("inactive", inactive)):
        result[key] = [item(r) for r in chosen]
        _public_prefixes(session, chosen, result[key])
    return result


def clear_all_overrides(session, project, actor):
    """Drop every manual move so the order is the calculation's again."""
    removed = session.execute(
        delete(SeedingOverride).where(SeedingOverride.project_id == project.id)
    ).rowcount
    if removed:
        audit(session, project, "reset_all", actor, removed=removed)
    return removed


# ---------------------------------------------------------------- tournament impact


def tournament_impact(session, tournament_id, *, limit=5):
    """How the official ranking moved with one tournament (SH-SOCIAL-01): the standings
    at its end with and without its sets, for the players who took part. None when no
    published ranking covers it or it does not count for rankings.
    """
    from app.competitions.models import Event, Tournament
    from app.integrations.models import ExternalMapping

    tournament = session.get(Tournament, tournament_id)
    if tournament is None or tournament.starts_at is None:
        return None
    project = session.scalar(
        select(SeedingProject)
        .where(
            SeedingProject.kind == "ranking",
            SeedingProject.published.is_(True),
            SeedingProject.current_run_id.is_not(None),
        )
        .order_by(SeedingProject.event_date.desc())
    )
    run = session.get(SeedingRun, project.current_run_id) if project else None
    if run is None:
        return None
    events = set(
        session.scalars(
            select(ExternalMapping.external_id)
            .join(Event, Event.id == ExternalMapping.event_id)
            .where(ExternalMapping.entity_type == "event", Event.tournament_id == tournament.id)
        )
    ) & ranked_events(session)
    start = utc(run.window_start)
    end = utc(tournament.ends_at or tournament.starts_at) + timedelta(hours=12)
    if not events or utc(tournament.starts_at) < start or end <= start:
        return None
    end = min(end, datetime.now(UTC))
    played = {
        pid
        for row in session.execute(
            select(SeedingSet.p1_player_id, SeedingSet.p2_player_id).where(
                SeedingSet.project_id == project.id, SeedingSet.startgg_event_id.in_(events)
            )
        )
        for pid in row
        if pid
    }
    if not played:
        return None
    params = default_parameters(session, project)
    after, _ = _standings(session, project, params, start, end)
    before = {
        r["player_id"]: i
        for i, r in enumerate(_standings(session, project, params, start, end, events)[0], 1)
    }
    rows = []
    for place, r in enumerate(after, 1):
        if r["player_id"] not in played:
            continue
        previous = before.get(r["player_id"])
        rows.append(
            dict(
                player_id=r["player_id"],
                gamer_tag=r["gamer_tag"],
                place=place,
                previous=previous,
                change=None if previous is None else previous - place,
            )
        )
    ids = [r["player_id"] for r in rows]
    mains = mains_by_startgg_player(session, ids)
    costumes = costumes_by_startgg_player(session, ids)
    for r in rows:
        r["mains"] = with_costume(
            [dict(x) for x in mains.get(r["player_id"], [])[:1]], costumes.get(r["player_id"])
        )
    up = sorted(
        (r for r in rows if (r["change"] or 0) > 0), key=lambda r: (-r["change"], r["place"])
    )
    down = sorted(
        (r for r in rows if (r["change"] or 0) < 0), key=lambda r: (r["change"], r["place"])
    )
    entered = sorted((r for r in rows if r["previous"] is None), key=lambda r: r["place"])
    return dict(
        slug=project.slug,
        name=project.name,
        up=up[:limit],
        down=down[:3],
        entered=entered[:limit],
        top=[r for r in rows if r["place"] <= 10],
    )


# ---------------------------------------------------------------- monthly ranking

ASUNCION = ZoneInfo("America/Asuncion")
MONTH_NAMES = (
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre"
).split()


def _month_start(year, month):
    if month > 12:
        year, month = year + 1, 1
    return datetime(year, month, 1, tzinfo=ASUNCION).astimezone(UTC)


def _standings(session, project, params, start, end, skip=frozenset()):
    """Eligible players of the ranking with only the sets played before `end`, in order,
    leaving out the start.gg events in `skip`."""
    entrants = [
        dict(player_id=e.startgg_player_id, gamer_tag=e.gamer_tag)
        for e in session.scalars(
            select(SeedingEntrant).where(SeedingEntrant.project_id == project.id)
        )
    ]
    allowed = ranked_events(session)
    sets = [
        {c.name: getattr(s, c.name) for c in SeedingSet.__table__.columns}
        for s in session.scalars(select(SeedingSet).where(SeedingSet.project_id == project.id))
        if s.startgg_event_id in allowed and s.startgg_event_id not in skip
    ]
    rows, summary = compute(
        entrants,
        sets,
        merges=project.merges or {},
        duplicates=project.duplicates or {},
        window_start=start,
        window_end=end,
        parameters=params,
        foreign=foreign_players(session, project.country_code),
    )
    return [r for r in rows if r["eligible"]], summary


def monthly(session, project, month=None):
    """The ranking as it stood at the end of a month, with each player's change of place
    against the end of the previous month (Mission 23). Nothing is stored: both are
    recalculated from the downloaded sets with the official parameters.
    """
    if project.kind != "ranking":
        raise InvalidRequest("Solo los rankings tienen resumen mensual.")
    run = session.get(SeedingRun, project.current_run_id) if project.current_run_id else None
    if run is None:
        raise InvalidRequest("El ranking todavía no tiene un cálculo.")
    start = utc(run.window_start)
    # Months go up to the last downloaded results, not to a window end in the future.
    last = min(
        utc(run.window_end),
        utc(project.data_cutoff) if project.data_cutoff else utc(run.window_end),
        datetime.now(UTC),
    )
    first_local = start.astimezone(ASUNCION)
    last_local = (last - timedelta(seconds=1)).astimezone(ASUNCION)
    months = []
    y, m = first_local.year, first_local.month
    while (y, m) <= (last_local.year, last_local.month):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    month = month or months[-1]
    if month not in months:
        raise InvalidRequest("Ese mes no está dentro del período del ranking.")
    year, number = (int(x) for x in month.split("-"))
    end = min(_month_start(year, number + 1), last)
    month_from = max(_month_start(year, number), start)
    params = default_parameters(session, project)
    now, summary = _standings(session, project, params, start, end)
    before = (
        {
            r["player_id"]: i
            for i, r in enumerate(_standings(session, project, params, start, month_from)[0], 1)
        }
        if month_from > start
        else None
    )
    ids = [r["player_id"] for r in now]
    mains = mains_by_startgg_player(session, ids)
    costumes = costumes_by_startgg_player(session, ids)
    rows = []
    for place, r in enumerate(now, 1):
        previous = before.get(r["player_id"]) if before is not None else None
        rows.append(
            dict(
                place=place,
                previous=previous,
                change=None if previous is None else previous - place,
                new=before is not None and previous is None,
                player_id=r["player_id"],
                gamer_tag=r["gamer_tag"],
                wins=r["wins"],
                losses=r["losses"],
                sets=r["sets"],
                mains=with_costume(
                    [dict(x) for x in mains.get(r["player_id"], [])[:1]],
                    costumes.get(r["player_id"]),
                ),
            )
        )
    _public_prefixes(session, now, rows)
    gone = (
        [p for p, _ in sorted(before.items(), key=lambda x: x[1]) if p not in set(ids)]
        if before is not None
        else []
    )
    method = params.method
    return dict(
        slug=project.slug,
        name=project.name,
        month=month,
        label=f"{MONTH_NAMES[number - 1]} de {year}",
        months=months,
        window_start=start,
        window_end=end,
        method=method,
        method_label=METHODS.get(method, {}).get("label", method),
        min_sets=params.min_sets,
        min_events=params.min_events,
        active_days=params.active_days,
        events=summary["offline_event_count"],
        sets=summary["set_count"],
        compared=before is not None,
        rows=rows,
        left=len(gone),
    )
