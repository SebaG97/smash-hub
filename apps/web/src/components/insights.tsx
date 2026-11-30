"use client";

import Link from "next/link";
import { useState } from "react";
import type React from "react";
import type { Main } from "../lib/api";
import { EventBracket } from "./bracket";
import { Resource } from "./competition-browser";
import { MainIcons, mainColor } from "./mains";
import { Prefix } from "./prefix";
import { ShareImage } from "./share-image";
import { TournamentLogo, type TournamentImages } from "./tournament-art";
import { TournamentSocial } from "./tournament-social";
import { PlayerAchievementsBlock } from "./achievements";

type Ref = {
  id: string;
  tag: string | null;
  mains?: Main[];
  prefix?: string | null;
};
export type Badge = { id: string; name: string; why: string };
export type PlayerInsights = {
  records: {
    biggest_upset: {
      opponent_id: string;
      opponent: string | null;
      tournament: string;
      tournament_id: string;
      round: string | null;
      factor: number;
      seed: number | null;
      opponent_seed: number | null;
      date: string;
    } | null;
    best_streak: number;
    current_streak: number;
    comebacks: number;
    titles: number;
    top8: number;
    tournaments: number;
    best_overperformance: {
      tournament: string;
      tournament_id: string;
      seed: number;
      placement: number;
    } | null;
    main_rival: { id: string; tag: string | null; sets: number } | null;
  };
  badges: Badge[];
};
type Upset = {
  winner: Ref;
  loser: Ref;
  factor: number;
  winner_seed: number | null;
  loser_seed: number | null;
  tournament?: string;
  tournament_id?: string;
  round?: string | null;
  date?: string;
};
type Leader = Ref & { value: number };
type MonthResult = {
  tournament: string;
  tournament_id: string;
  placement: number;
  entrants: number | null;
  seed: number | null;
  // The bracket's own numbers: placement and seed above are counted among locals only.
  overall_placement?: number;
  overall_seed?: number | null;
  upsets: number;
  top10_wins: number;
  points: number;
};
type MonthRegion = {
  region: string;
  name: string;
  winner: (Ref & { points: number; results: MonthResult[] }) | null;
  runners: { id: string; tag: string | null; points: number }[];
};
/** Mission 21: the month's best player per region (Gran Asunción, Ciudad del Este). */
export type PlayerOfMonth = {
  month: string;
  label: string;
  in_progress: boolean;
  months: string[];
  regions: MonthRegion[];
};
type CommunityRecords = {
  player_of_month: PlayerOfMonth | null;
  streaks: Leader[];
  rivalries: { a: Ref; b: Ref; sets: number; a_wins: number; b_wins: number }[];
  upsets: Upset[];
  comebacks: Leader[];
  most_active: Leader[];
  titles: Leader[];
};
type SummaryEvent = {
  id: string;
  name: string | null;
  main: boolean;
  entrants: number | null;
};
type TournamentSummary = {
  event_id: string;
  event?: string | null;
  main?: boolean;
  events?: SummaryEvent[];
  entrants: number | null;
  top: (Ref & { placement: number; seed: number | null })[];
  upsets: Upset[];
  overperformers: (Ref & { seed: number; placement: number })[];
};
export type CalendarItem = {
  name: string;
  slug?: string;
  images?: TournamentImages;
  url: string;
  starts_at: string | null;
  city: string | null;
  venue: string | null;
  attendees: number | null;
};

function tint(mains?: Main[]) {
  const color = mainColor(mains);
  return color ? ({ "--main": color } as React.CSSProperties) : undefined;
}

function PlayerLink({ p, size = 26 }: { p: Ref; size?: number }) {
  return (
    <span className="who">
      <MainIcons mains={p.mains?.slice(0, 1)} size={size} />
      <Prefix prefix={p.prefix} />
      <Link href={`/players/${p.id}`}>{p.tag}</Link>
    </span>
  );
}

/** Profile: badges earned and personal records. */
export function PlayerAchievements({ id }: { id: string }) {
  return (
    <Resource<PlayerInsights> path={`insights/players/${id}`} optional>
      {(d) => (
        <>
          <PlayerAchievementsBlock
            id={id}
            fallback={
              <section aria-labelledby="badges-title">
                <h2 id="badges-title">Emblemas</h2>
                {d.badges.length ? (
                  <ul className="badges">
                    {d.badges.map((b) => (
                      <li key={b.id} data-tone="bone">
                        <strong>{b.name}</strong>
                        <span>{b.why}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="seeding-lead">
                    Todavía no ganó emblemas. Se consiguen ganando torneos,
                    dando sorpresas, remontando sets o encadenando victorias.
                  </p>
                )}
              </section>
            }
          />
          <section aria-labelledby="records-title">
            <h2 id="records-title">Récords</h2>
            <dl className="facts">
              <div>
                <dt>Racha más larga</dt>
                <dd>{d.records.best_streak} sets seguidos</dd>
              </div>
              <div>
                <dt>Racha actual</dt>
                <dd>{d.records.current_streak} sets</dd>
              </div>
              <div>
                <dt>Remontadas</dt>
                <dd>{d.records.comebacks} sets</dd>
              </div>
              <div>
                <dt>Títulos</dt>
                <dd>{d.records.titles}</dd>
              </div>
              {d.records.biggest_upset && (
                <div className="fact-wide">
                  <dt>Mayor sorpresa</dt>
                  <dd>
                    Siendo seed {d.records.biggest_upset.seed} le ganó a{" "}
                    <Link
                      href={`/players/${d.records.biggest_upset.opponent_id}`}
                    >
                      {d.records.biggest_upset.opponent}
                    </Link>{" "}
                    (seed {d.records.biggest_upset.opponent_seed}) en{" "}
                    {d.records.biggest_upset.tournament}.
                  </dd>
                </div>
              )}
              {d.records.best_overperformance && (
                <div className="fact-wide">
                  <dt>Mejor actuación</dt>
                  <dd>
                    Entró como seed {d.records.best_overperformance.seed} y
                    terminó {d.records.best_overperformance.placement}.º en{" "}
                    <Link
                      href={`/tournaments/${d.records.best_overperformance.tournament_id}`}
                    >
                      {d.records.best_overperformance.tournament}
                    </Link>
                    .
                  </dd>
                </div>
              )}
              {d.records.main_rival && (
                <div className="fact-wide">
                  <dt>Rival más frecuente</dt>
                  <dd>
                    <Link href={`/players/${d.records.main_rival.id}`}>
                      {d.records.main_rival.tag}
                    </Link>
                    , {d.records.main_rival.sets} sets.
                  </dd>
                </div>
              )}
            </dl>
          </section>
        </>
      )}
    </Resource>
  );
}

function UpsetRow({ u }: { u: Upset }) {
  return (
    <li>
      <span className="factor" title="Factor de sorpresa">
        +{u.factor}
      </span>
      <span>
        <PlayerLink p={u.winner} /> <small>(seed {u.winner_seed})</small> le
        ganó a <PlayerLink p={u.loser} /> <small>(seed {u.loser_seed})</small>
        {u.tournament && (
          <small>
            {" "}
            en{" "}
            <Link href={`/tournaments/${u.tournament_id}`}>{u.tournament}</Link>
          </small>
        )}
      </span>
    </li>
  );
}

function LeaderList({
  title,
  rows,
  unit,
}: {
  title: string;
  rows: Leader[];
  unit: string;
}) {
  return (
    <section>
      <h3>{title}</h3>
      <ol className="leaders">
        {rows.map((r) => (
          <li key={r.id} style={tint(r.mains)}>
            <PlayerLink p={r} />
            <span>
              {r.value} {unit}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function why(r: MonthResult) {
  const extra = [
    r.seed ? `siendo seed ${r.seed}` : "",
    r.upsets ? `${r.upsets} ${r.upsets === 1 ? "sorpresa" : "sorpresas"}` : "",
  ].filter(Boolean);
  // Guests of another country don't compete for it: the place counts among locals.
  const place =
    r.overall_placement && r.overall_placement !== r.placement
      ? `${r.placement}.º entre los locales (${r.overall_placement}.º de ${r.entrants ?? "?"})`
      : `${r.placement}.º de ${r.entrants ?? "?"}`;
  return `${place} en ${r.tournament}${extra.length ? ` (${extra.join(", ")})` : ""}`;
}

function points(n: number) {
  return n.toLocaleString("es-PY", { maximumFractionDigits: 1 });
}

/** One region's player of the month: who, the results that got them there, who followed. */
function MonthRegionCard({ m, r }: { m: PlayerOfMonth; r: MonthRegion }) {
  const w = r.winner;
  return (
    <div className="spotlight" style={w ? tint(w.mains) : undefined}>
      {w && <MainIcons mains={w.mains?.slice(0, 1)} size={72} />}
      <div>
        <p className="eyebrow">
          Jugador del mes · {r.name} · {m.label}
          {m.in_progress ? " (en curso)" : ""}
        </p>
        {w ? (
          <>
            <h3>
              <Prefix prefix={w.prefix} />
              <Link href={`/players/${w.id}`}>{w.tag}</Link>
            </h3>
            <p>
              {points(w.points)} puntos:{" "}
              {w.results.map((res, i) => (
                <span key={res.tournament_id}>
                  {i > 0 && "; "}
                  {why(res)}
                </span>
              ))}
              .
            </p>
            {r.runners.length > 0 && (
              <p className="seeding-lead">
                Le siguen{" "}
                {r.runners
                  .map((x) => `${x.tag} (${points(x.points)})`)
                  .join(" y ")}
                .
              </p>
            )}
          </>
        ) : (
          <p>Sin torneos este mes.</p>
        )}
      </div>
    </div>
  );
}

export function PlayerOfMonthCard({ p }: { p: PlayerOfMonth }) {
  const winners = p.regions.filter((r) => r.winner);
  return (
    <>
      <div className="spotlights">
        {p.regions.map((r) => (
          <MonthRegionCard key={r.region} m={p} r={r} />
        ))}
      </div>
      {winners.length > 0 && (
        <ShareImage
          key={p.month}
          endpoint={`/og/jugador-del-mes?month=${p.month}`}
          filename={`jugador-del-mes-${p.month}.png`}
          label="Descargar imagen del jugador del mes"
          rows={winners.map((r) => ({
            place: 1,
            tag: r.winner!.tag,
            mains: r.winner!.mains,
          }))}
        />
      )}
    </>
  );
}

/** /estadisticas: the player of the month with its history, month by month. */
function PlayerOfMonthHistory({ latest }: { latest: PlayerOfMonth }) {
  const [month, setMonth] = useState(latest.month);
  const at = latest.months.indexOf(month);
  const go = (step: number) => setMonth(latest.months[at + step]);
  return (
    <section aria-labelledby="month-title">
      <h2 id="month-title">Jugador del mes</h2>
      <p className="seeding-lead">
        Premia superar lo esperado: lo que más suma es terminar por encima de su
        seed y dar sorpresas (más si le ganó a un top 10). La posición suma poco
        y resta perder contra alguien mucho peor seedeado. Valen sus tres
        mejores torneos del mes. Hay uno por región: Gran Asunción y Ciudad del
        Este.
      </p>
      <p className="month-nav">
        <button
          type="button"
          className="link-button"
          disabled={at <= 0}
          onClick={() => go(-1)}
        >
          ← Mes anterior
        </button>
        <button
          type="button"
          className="link-button"
          disabled={at >= latest.months.length - 1}
          onClick={() => go(1)}
        >
          Mes siguiente →
        </button>
      </p>
      {month === latest.month ? (
        <PlayerOfMonthCard p={latest} />
      ) : (
        <Resource<PlayerOfMonth>
          key={month}
          path={`insights/player-of-month?month=${month}`}
        >
          {(m) => <PlayerOfMonthCard p={m} />}
        </Resource>
      )}
    </section>
  );
}

/** /estadisticas: community records and curiosities. */
export function RecordsPage() {
  return (
    <div className="competition-page">
      <h1>Récords y curiosidades</h1>
      <p className="seeding-lead">
        Salen de todos los torneos importados. Una sorpresa es ganarle a alguien
        con mejor seed: el número indica cuántas rondas de bracket de diferencia
        había entre los dos.
      </p>
      <Resource<CommunityRecords> path="insights/records">
        {(d) => (
          <>
            {d.player_of_month && (
              <PlayerOfMonthHistory latest={d.player_of_month} />
            )}
            <section>
              <h2>Mayores sorpresas</h2>
              <ol className="upsets">
                {d.upsets.map((u, i) => (
                  <UpsetRow key={i} u={u} />
                ))}
              </ol>
            </section>
            <section>
              <h2>Rivalidades clásicas</h2>
              <ol className="leaders">
                {d.rivalries.map((r) => (
                  <li key={`${r.a.id}-${r.b.id}`}>
                    <span className="rivalry">
                      <PlayerLink p={r.a} /> <strong>{r.a_wins}</strong>
                      <span>–</span>
                      <strong>{r.b_wins}</strong> <PlayerLink p={r.b} />
                    </span>
                    <span>{r.sets} sets</span>
                  </li>
                ))}
              </ol>
            </section>
            <div className="record-columns">
              <LeaderList
                title="Rachas más largas"
                rows={d.streaks}
                unit="sets seguidos"
              />
              <LeaderList
                title="Más remontadas"
                rows={d.comebacks}
                unit="sets"
              />
              <LeaderList title="Más títulos" rows={d.titles} unit="torneos" />
              <LeaderList
                title="Más activos"
                rows={d.most_active}
                unit="torneos"
              />
            </div>
          </>
        )}
      </Resource>
    </div>
  );
}

/** Tournament page: top 8 with mains, upsets and who beat their seed. */
export function TournamentSummaryBlock({
  id,
  event: chosen,
  embedded = false,
}: {
  id: string;
  /** Embedded in the tournament's event tabs: that tab picks the event. */
  event?: string | null;
  /** Without its own event tabs and bracket (the tournament page shows them). */
  embedded?: boolean;
}) {
  // A tournament with an amateur (or ladder…) bracket shows one tab per singles event.
  const [picked, setEvent] = useState<string | null>(null);
  const event = embedded ? (chosen ?? null) : picked;
  const query = event ? `&event=${event}` : "";
  return (
    <Resource<TournamentSummary>
      path={`insights/tournaments/${id}${event ? `?event=${event}` : ""}`}
      optional
    >
      {(s) => (
        <section className="tournament-summary" aria-label="Resumen">
          {!embedded && <h2>Resultados</h2>}
          {!embedded && (s.events?.length ?? 0) > 1 && (
            <div className="event-tabs" role="tablist" aria-label="Eventos">
              {s.events!.map((e) => (
                <button
                  key={e.id}
                  type="button"
                  role="tab"
                  aria-selected={e.id === s.event_id}
                  onClick={() => setEvent(e.id)}
                >
                  {e.name}
                  <small>
                    {e.main ? "Principal" : "Secundario"}
                    {e.entrants ? ` · ${e.entrants}` : ""}
                  </small>
                </button>
              ))}
            </div>
          )}
          {s.main === false && !embedded && (
            <p className="seeding-lead">
              Evento secundario: no cuenta para el ranking ni para títulos y
              podios.
            </p>
          )}
          <ol className="standings">
            {s.top.map((p) => (
              <li key={p.id} style={tint(p.mains)}>
                <span className="place">{p.placement}</span>
                <span>
                  <Prefix prefix={p.prefix} />
                  <Link href={`/players/${p.id}`}>{p.tag}</Link>{" "}
                  <MainIcons mains={p.mains} size={28} />
                </span>
                <small>seed {p.seed ?? "–"}</small>
              </li>
            ))}
          </ol>
          <ShareImage
            key={s.event_id}
            endpoint={`/og/tournament/${id}${event ? `?event=${event}` : ""}`}
            filename={`top-${id}${event ? `-${event.slice(0, 8)}` : ""}.png`}
            label="Descargar imagen del top"
            tournamentLogo
            rowsPath={`insights/tournaments/${id}?limit=12${query}`}
          />
          <TournamentSocial
            key={`social-${s.event_id}`}
            id={id}
            event={event}
          />
          {s.upsets.length > 0 && (
            <>
              <h3>Sorpresas</h3>
              <ol className="upsets">
                {s.upsets.map((u, i) => (
                  <UpsetRow key={i} u={u} />
                ))}
              </ol>
            </>
          )}
          {s.overperformers.length > 0 && (
            <>
              <h3>Rindieron por encima de su seed</h3>
              <ul className="leaders">
                {s.overperformers.map((p) => (
                  <li key={p.id} style={tint(p.mains)}>
                    <PlayerLink p={p} />
                    <span>
                      seed {p.seed}, terminó {p.placement}.º
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {!embedded && <EventBracket eventId={s.event_id} />}
        </section>
      )}
    </Resource>
  );
}

/** Home: upcoming tournaments in Paraguay from start.gg. */
export function UpcomingTournaments() {
  return (
    <Resource<{ items: CalendarItem[] }> path="insights/calendar" optional>
      {(d) =>
        d.items.length ? (
          <ul className="recent">
            {d.items.slice(0, 5).map((t) => (
              <li key={t.url}>
                <time dateTime={t.starts_at ?? undefined}>
                  {t.starts_at
                    ? new Date(t.starts_at).toLocaleDateString("es-PY", {
                        timeZone: "America/Asuncion",
                        day: "numeric",
                        month: "short",
                      })
                    : ""}
                </time>
                {t.slug ? (
                  <Link className="with-logo" href={`/previa/${t.slug}`}>
                    <TournamentLogo images={t.images} size={28} />
                    {t.name}
                  </Link>
                ) : (
                  <a
                    className="with-logo"
                    href={t.url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <TournamentLogo images={t.images} size={28} />
                    {t.name}
                  </a>
                )}
                <span>
                  {t.city ?? ""}
                  {t.attendees ? `, ${t.attendees} inscritos` : ""}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="seeding-lead">No hay torneos anunciados en start.gg.</p>
        )
      }
    </Resource>
  );
}
