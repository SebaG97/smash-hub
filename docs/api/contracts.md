# Contratos iniciales

Base: `/api/v1`. JSON UTF-8. Versión de aplicación `0.1.0`. Sin autenticación en estas rutas públicas de lectura. Las únicas escrituras son las de seeding (Misión 05), protegidas con clave de administración.

| Método y ruta | Éxito | Error previsto |
| --- | --- | --- |
| GET /health/live | 200 `{"status":"alive"}` | Independiente de PostgreSQL |
| GET /health/ready | 200 `{"status":"ready"}` | 503 `{"status":"unavailable"}` |
| GET /meta | 200, estructura debajo | 500 genérico ante fallo inesperado |

```json
{"name":"Smash PY Hub","version":"0.1.0","api_version":"v1","capabilities":["health","metadata","tournaments","events","players","results","statistics","head-to-head"]}
```

Readiness ejecuta `SELECT 1` con timeout de conexión de 3 segundos y statement timeout de 5 segundos. Confirma conectividad, no estado de migración ni disponibilidad de proveedores. Consultar Alembic para comprobar revisión instalada. Liveness no usa ningún servicio externo.

OpenAPI se genera en `/api/openapi.json`; Swagger UI en `/api/docs` y ReDoc en `/api/redoc`. Los esquemas de respuesta están declarados con Pydantic. [Snapshot del contrato](openapi.json) generado desde la factory y verificado por tests.

Fallos inesperados devuelven `{"detail":"Internal server error"}` sin traceback. CORS acepta únicamente los orígenes explícitos configurados y GET. La API pública no acepta tokens de start.gg; solo la CLI utiliza el secreto de entorno.

Los contratos internos `ExternalReference` y `CompetitionProvider` reservan referencia de proveedor, fecha de sincronización y consulta de torneos. `RankingScope` y `RankingCalculator` reservan el ámbito competitivo sin implementar Glicko-2. No son endpoints disponibles.

## Consultas competitivas Misión 02

| Ruta GET bajo /api/v1 | Respuesta |
| --- | --- |
| /tournaments | Page[TournamentView] |
| /tournaments/{id} | TournamentView |
| /tournaments/{id}/events | Page[EventView] |
| /events/{id} | EventView |
| /events/{id}/entrants | Page[EntrantView] con integrantes individuales |
| /events/{id}/sets | Page[SetView] con lados, score nullable y ganador |
| /players | Page[PlayerView] |
| /players/{id} | PlayerDetail con aliases y history paginado |

Page = `{items, total, page, page_size}`. page >= 1; page_size predeterminado 20, máximo 100. Parámetros inválidos: 422. UUID válido inexistente o entidad de torneo no publicado: 404. Colección vacía o página fuera de rango: 200 con items vacío. No existe POST de importación: 405 en rutas de lectura.

Filtros: tournaments admite q por nombre, status y game_id; events por torneo admite game_id; entrants admite q por nombre; sets admite status; players admite q por tag actual o alias. q máximo 120 caracteres, coincidencia literal sin semántica de comodines SQL. Orden estable con UUID de desempate: torneos por inicio descendente (null al final); eventos por nombre; entrants por placement, seed (null al final); sets por finalización descendente; jugadores por tag. Historial de jugador por fecha de torneo descendente y evento/entrant; page/page_size controlan history.

TournamentView distingue participant_count (personas del torneo) de entrant_count (suma de inscripciones a eventos); una persona puede contar en varias inscripciones. games enumera juegos de sus eventos, source el proveedor y synced_at la última sincronización completa. EventView cuenta entrants persistidos y expone tamaño de equipo estructurado. Placement solo se publica como final cuando la fuente lo marca isFinal. Scores y fechas ausentes permanecen null; estado observado y resolución se muestran por separado (ver Misión 02.1), sin convertirlos en victorias jugadas.

Las colecciones se consultan mediante SELECT paginados y agregados de lote, evitando consultas por cada fila en endpoints públicos. No se devuelven IDs globales de proveedor, job IDs, conflictos, payloads, tokens, localización de jugadores ni contactos. Las entidades se filtran por tournament.published; una reimportación fallida mantiene la versión anterior confirmada.

Regenerar OpenAPI y diccionario con `python scripts/generate_schema_docs.py` desde raíz, en un entorno con dependencias de API. El snapshot se verifica con test_openapi_snapshot.

## Misión 02.1 — Semántica de sets

`GET /events/{id}/sets` separa estado y resolución. `status` ahora es lifecycle_status: pending, in_progress, completed, not_played o unknown. `resolution`: unresolved, played, dq, bye, placeholder o conditional_unused. Se agregan classification_reason (evidencia de clasificación), source_state entero nullable, round_number, stats_eligible y ranking_eligible. El JSON original y los IDs externos permanecen administrativos.

Filtros tipados: status, resolution y view=matches|bracket|all. Default matches excluye placeholder y conditional_unused; bracket contiene esas entradas y all conserva acceso al conjunto completo. Filtros se intersectan: para pedir placeholders explícitamente usar view=bracket o all. Un parámetro no admitido devuelve 422. La paginación y orden estable se aplican después de filtrar.

completed no significa victoria/derrota jugada: BYE y DQ tienen lifecycle completed pero su resolución propia y ambas elegibilidades false. Un final sin scores suficientes tiene status=completed, resolution=unresolved y no es elegible. El campo status interno legado de PostgreSQL no se publica. Este cambio de semántica del contrato inicial de Misión 02 se coordina con la web en la misma entrega; no hay clientes publicados ni despliegue automático.

La vista de evento separa «Sets y resultados» de «Posiciones del bracket y rondas no disputadas». BYE se muestra como pase libre sin partido jugado; DQ como descalificación excluida de victorias/derrotas jugadas; el avance por BYE/DQ no se etiqueta como victoria jugada. Un placeholder/reset no utilizado no muestra un oponente ficticio ni la etiqueta Pendiente.

## Estadísticas Misión 03

| GET bajo `/api/v1/players/{id}` | Respuesta |
| --- | --- |
| `/statistics` | StatisticsView: jugador, filtros y agregados competitivos |
| `/breakdown` | BreakdownView: datos de los gráficos del perfil (récord por mes, últimos 10 sets, rachas, marcadores, games, winners/losers, sets al último game, récord por franja del ranking publicado más reciente, mejores victorias, posición por torneo y games por personaje). Las franjas y mejores victorias quedan vacías sin ranking publicado o en dobles |
| `/matches` | MatchPage: historial descendente de sets elegibles |
| `/opponents` | OpponentPage: rivales por cantidad descendente y UUID ascendente |
| `/placements` | PlacementPage: placements finales confirmados por evento |
| `/head-to-head/{opponent_id}` | HeadToHeadView: identidades, totales simétricos e history ascendente paginado |

Todos requieren `game_id: UUID`; opcionales `mode=singles|doubles` (default singles), `tournament_id`, `community_id`, `date_from`, `date_to`. El juego es obligatorio para impedir agregados multijuego. Los listados y H2H aceptan page>=1 y page_size 1..100 (default 20); statistics y breakdown no aceptan parámetros de paginación. País/región pendientes: se rechazan, al igual que cualquier parámetro no admitido. Los timestamps requieren offset, usan `[desde,hasta)` y desde<hasta. Sets se filtran por completed_at; inscripciones/placements por inicio de torneo porque no tienen otra fecha propia. Fechas desconocidas se excluyen de ventanas fechadas y quedan null en consultas históricas sin fecha.

Cada set de `/matches` y del historial H2H trae además `seed` y `opponent_seed` (seed de cada lado en ese evento), `upset` (ganó el de peor seed según los escalones de start.gg; siempre false si el torneo marcó sus seeds como poco confiables) y `characters` / `opponent_characters` (`{name, icon}` en orden de primer uso).

`filters` aparece en todas las respuestas; las páginas contienen items,total,page,page_size,filters. El total se calcula antes de paginar; history H2H tiene esa misma forma y sus totales globales no dependen de la página. Todos los órdenes se desempatan con UUID; fechas null al final. Sin sets: W/L y cantidades son 0, porcentajes/fechas/último torneo/mejor placement ausentes son null. A/B y B/A conservan sets, invirtiendo W/L y scores. Comparación consigo mismo: 422. Jugador inexistente o sin participación publicada: 404; juego/torneo/comunidad sin coincidencias: 200 vacío. Filtros inválidos/desconocidos: 422. No se exponen resultados administrativos en estas rutas.

`PlayerDetail` añade `scopes: [{game_id,game_name,mode}]`, con ámbitos confirmados de inscripciones públicas, sin afirmar sets jugados. Un registro sin puntuaciones puede ser elegible exclusivamente para W/L bajo la excepción de evidencia del clasificador compartido; su motivo se devuelve explícitamente sin cambiar flags persistidos de auditoría. Ver [reglas, fórmulas y dobles](../statistics.md) y ADR-010. El snapshot OpenAPI incluye modelos tipados y validación; la suite comprueba igualdad con la factory.

## Seeding (Misión 05)

| Método y ruta bajo /api/v1 | Acceso | Respuesta |
| --- | --- | --- |
| GET /seeding?kind=seeding\|ranking | público | `[{slug, name, kind, country_code, event_date, window_start}]` |
| GET /seeding/{slug} | público | Evento, período, corte de datos, estado de la descarga, conteos del dataset, fusiones, último cálculo y `seeds` (seed final, seed del método, métricas, `reasons`, `flags`, `override`) |
| GET /seeding/{slug}/export.csv | público | CSV UTF-8 con BOM, en el orden final |
| GET /seeding/{slug}/session | admin | Valida la clave y devuelve el nombre registrado |
| GET /seeding/{slug}/audit | admin | Últimos 100 cambios |
| POST /seeding/{slug}/recalculate | admin | `{window_start?, window_end?, refresh?, parameters?, method?}`. `method` cambia solo el método oficial y conserva el resto de los parámetros. Sin `refresh`: 200 y nuevo cálculo con los datos cargados. Con `refresh`: 202 y descarga de start.gg en segundo plano |
| PUT /seeding/{slug}/overrides/{player_id} | admin | `{seed, reason}` fija el seed del jugador |
| DELETE /seeding/{slug}/overrides/{player_id} | admin | Quita el ajuste manual |

Acceso (ADR-021): sesión `sh_session` de una cuenta `admin` o `superadmin` (las escrituras, con `X-Requested-With: smashhub`); el registro guarda su usuario. Durante la transición también `Authorization: Bearer <ADMIN_TOKEN>` (con `X-Admin-Name` opcional, registrado como `clave:<nombre>`) mientras `ADMIN_TOKEN_EXPIRES` esté vigente. Errores: 401 sin sesión o clave incorrecta o vencida, 403 sesión sin rol o sin el encabezado, 429 demasiados fallos, 404 proyecto inexistente, 409 descarga en curso, 422 período o seed inválidos (`detail` en español). Las fechas llevan zona horaria y el final del período es exclusivo. `window_start` no puede ser anterior a los datos descargados salvo con `refresh`.

### Métodos y rankings (Misión 05.1, ADR-012)

`GET /seeding/{slug}` agrega `kind` (`seeding` o `ranking`), `country_code`, `method` (método oficial) y `methods` (`[{id, label, description}]`). Cada fila de `seeds` agrega `scores` y `ranks` por método, `reasons_by_method`, `elo`, `bradley_terry`, `weighted_bt`, `mixed` (con sus partes `mixed_h2h` y `mixed_placements`, además de `mixed_bt`, `field_points` y `field_events`), `points`, `win_rate`, `wilson` y `eligible` (en rankings, si llega al mínimo de sets). Métodos: `combined`, `glicko2`, `glicko1`, `elo`, `bradley_terry`, `weighted_bt` (Bradley-Terry con sets ponderados por antigüedad, online y cruces repetidos; parámetros `half_life_days` y `online_weight`), `mixed` (1v1 + posiciones según el nivel de cada torneo, ADR-025; parámetros `mixed_placement_weight`, `mixed_half_life_days`, `mixed_prior`, `mixed_top_events` y `mixed_field_top`), `points`, `wilson`. En rankings `PUT /overrides` responde 422.

### Administración desde la web (Misión 05.2)

| Método y ruta bajo /api/v1 | Acceso | Respuesta |
| --- | --- | --- |
| GET /seeding/session | admin | Valida la clave sin elegir proyecto |
| POST /seeding | admin | `{kind, name, slug?, event_url? (seeding), country? (ranking), window_start, end, download=true}` → 201 `{slug, kind, downloading}`. 409 si el slug existe; 422 si el link no es de start.gg o el evento no existe |
| PUT /seeding/{slug}/merges | admin | `{from_player_id, to_player_id}`; el destino tiene que estar en la lista. En un seeding, dos inscritos se marcan como duplicados, no se fusionan |
| DELETE /seeding/{slug}/merges/{player_id} | admin | Deshace la fusión |
| PUT /seeding/{slug}/duplicates | admin | `{player_id, keep_player_id}`, solo seeding |
| DELETE /seeding/{slug}/duplicates/{player_id} | admin | Deshace la marca |

Cada cambio de identidad recalcula al instante si el proyecto ya tiene datos. `GET /seeding/{slug}` agrega `merge_candidates`: IDs con el mismo tag normalizado que un jugador de la lista, con sus sets. Son sugerencias, no fusiones.

## Jugadores con mains e importación web (Misión 06, ADR-013)

`GET /players` y `GET /players/{id}` agregan `mains`: `[{character, games, share}]`, los personajes más usados en partidas de singles de sets elegibles (2 en el listado, 5 en la ficha). Puede venir vacío si los torneos no informaron personajes.

| Método y ruta bajo /api/v1 | Acceso | Respuesta |
| --- | --- | --- |
| POST /imports/startgg | admin | `{source: "country", country, window_start, end}` o `{source: "links", urls: [...]}` → 202. 409 si ya hay una importación en curso; 422 sin token de start.gg o con links que no son de start.gg |
| GET /imports/status | admin | `{status, total, done, current, results: [{slug, name, status, error?, counts?, conflicts?}]}` |

## Marca de ranking e íconos (Misión 07)

`TournamentView` agrega `counts_for_ranking` (por defecto `true`). `PUT /tournaments/{id}/ranking` (admin) recibe `{counts}` y recalcula al instante los rankings que ya tienen datos. Los sets de eventos de torneos desmarcados no cuentan en ningún ranking; `GET /seeding/{slug}` de un ranking lista sus nombres en `excluded_tournaments`. Los mains (`MainView`) agregan `icon`, el ícono de stock de start.gg (solo URLs de `images.start.gg`), y las filas de seeding y ranking incluyen `mains` del jugador según los torneos importados al hub.

### Vista pública y borradores (Misión 08)

`GET /seeding` y `GET /seeding/{slug}` aceptan la clave de forma opcional. Sin clave: solo publicados y una vista reducida (`public: true`, `method_label`, `seeds: [{seed, gamer_tag, mains, ...}]`). Con clave: la vista completa (`public: false`, `published`). `PUT /seeding/{slug}/publish` (admin) recibe `{published}`. `export.csv` pasa a requerir la clave.

### Mains en el seeding (Misión 09)

En un seeding, `mains` de cada fila sale de los últimos 40 sets del jugador en start.gg, en cualquier torneo, así que los extranjeros también los tienen. Si no hay datos, se usan los mains de los torneos importados al hub.

## Emblemas, récords y calendario (Misión 13, ADR-014)

GET públicos bajo `/api/v1/insights`, calculados sobre los sets elegibles de singles de torneos publicados:

| GET | Respuesta |
| --- | --- |
| `/players/{id}` | `{records, badges}`. `records`: `biggest_upset`, `best_streak`, `current_streak`, `comebacks`, `titles`, `top8`, `tournaments`, `best_overperformance`, `main_rival`. 404 si el jugador no tiene sets ni ubicaciones |
| `/records` | `player_of_month`, `streaks`, `rivalries`, `upsets`, `comebacks`, `most_active`, `titles`, con `mains` de cada jugador |
| `/tournaments/{id}` | Evento con más jugadores: `entrants`, `top` (8), `upsets` (5), `overperformers` (3). 404 sin ubicaciones |
| `/calendar` | `{items: [{name, url, starts_at, city, venue, attendees}]}`; `unavailable: true` si start.gg no responde |

| Emblema | Regla |
| --- | --- |
| `lider` Líder indiscutible | 1.º del ranking publicado |
| `trofeos` / `campeon` | 3 o más títulos / al menos uno (eventos de 8 o más) |
| `david` David contra Goliat | Una sorpresa de factor 3 o más |
| `remontadas` Maestro de las remontadas | 5 o más sets ganados tras perder la primera partida |
| `racha` Racha imparable | 10 o más sets ganados seguidos |
| `top8` Siempre en el top 8 | 5 o más top 8 en eventos de 16 o más |
| `incansable` | 15 o más torneos |
| `especialista` / `camaleon` | Con 30 partidas o más: un personaje en el 90 % / 4 personajes con 5 partidas o más |
| `nuevo` Nuevo en la escena | Primer torneo en los últimos 60 días de datos |

Imágenes para redes (web, PNG 1080×1080): `/og/tournament/{id}`, `/og/ranking/{slug}`, `/og/seeding/{slug}` (solo publicados).

## Trajes e imagen de podio (Misión 14, ADR-015)

- `MainView` y los mains de seeding y ranking agregan `costume` (1 a 8; 1 es el traje por defecto).
- `PUT /api/v1/players/{id}/costume` (admin) recibe `{character, costume}`. 401 sin clave, 404 si el jugador no existe, 422 con un personaje desconocido o un traje fuera de 1–8.
- El jugador vinculado elige su traje desde su cuenta. `GET /api/v1/links/mine` agrega `player.mains` (con `costume`), y `PUT /api/v1/links/mine/costume` (sesión de usuario) recibe `{character, costume}`: responde 409 sin ficha vinculada y 422 con un personaje desconocido. Los organizadores lo eligen desde el editor de la imagen con `PUT /api/v1/seeding/costumes/{id de start.gg}` (admin), que responde 422 si ese jugador todavía no tiene ficha en el hub. Las tres vías guardan lo mismo (`players.costumes`), y queda la última elección.
- `GET /api/v1/insights/tournaments/{id}` acepta `limit` (1–16, por defecto 8); la imagen pide 12.
- Web: `/renders/{personaje}/{traje}?w=160|320|640` devuelve el render oficial recortado (PNG). Las imágenes de `/og/*` muestran el podio con los 12 primeros.
- `POST` a `/og/tournament/{id}`, `/og/ranking/{slug}` y `/og/seeding/{slug}` (multipart, como organizador: la cookie de sesión, que la ruta reenvía a la API, o la clave en `Authorization` durante la transición): campos `image-0` a `image-11` reemplazan la imagen de cada fila. 401 sin organizador válido, 413 si una pesa más de 5 MB, 422 si no es una imagen. No se guardan.

## Personajes, matchups y vistas previas (Misión 15)

| GET | Respuesta |
| --- | --- |
| `/api/v1/insights/characters` | `{games, items: [{character, games, share, win_rate, players, top_players: [{id, tag, games, win_rate, mains}]}]}`, de más a menos jugado |
| `/api/v1/insights/players/{id}/matchups` | `{items: [{character, games, wins, win_rate}]}`: partidas contra cada personaje rival |

Cuentan las partidas de singles de sets elegibles de torneos publicados en las que start.gg informa el personaje de los dos lados (sin «Random Character»). Los porcentajes son de partidas, no de sets. `games` en `/characters` es el total de partidas; la suma de `items[].games` lo duplica porque cada partida tiene dos personajes.

Vistas previas (web): las fichas de jugador, torneos, rankings y seedings publicados declaran `og:title`, `og:description` y `og:image` con URLs absolutas del dominio por el que se entró. `/og/player/{id}` es la tarjeta del jugador (PNG 1200×630); torneos y rankings usan la imagen de podio.

## Previa de un torneo (Misión 16)

`GET /api/v1/insights/upcoming/{slug}` (slug de start.gg sin `tournament/`, solo `a-z`, `0-9` y `-`): lee de start.gg el torneo y los inscritos de su evento presencial de singles de Ultimate (el de más inscritos). Es solo lectura; la respuesta de start.gg queda 15 minutos en memoria y lo demás se arma en cada pedido, así que publicar o despublicar el seeding se ve al instante. 404 si start.gg no conoce el torneo, 502 si no responde, 422 con un slug inválido.

`GET /api/v1/insights/upcoming/{slug}/pools`: el seeding oficial publicado de ese evento repartido en los pools de la primera fase de start.gg, para el público (solo lectura). Devuelve `phase` y `pools` (`id`, `name`, `players` con `seed`, `pool_seed`, `player_id` de start.gg, `id` del hub o `null`, `tag`, `prefix`, `mains` y `country`), sin las herramientas de los organizadores. 404 sin seeding publicado o si start.gg todavía no armó los pools, 502 si start.gg no responde.

- `seeding`: `seeding` si hay un seeding del hub publicado para ese evento; si no, `none`. Sin seeding oficial no hay proyección: todos los `seed` son `null`, `favorites` y `crossings` vienen vacíos y los inscritos se ordenan por sets ganados en el hub.
- `entrants`: `[{seed, tag, id (jugador del hub o null), ranked, wins, losses, recent_wins, recent_losses (últimos 60 días de datos), streak, mains}]`.
- `favorites` (los 4 primeros seeds), `on_fire` (racha actual de 3 sets o más), `crossings` (el top 8 del lado de winners si se cumplen los seeds: 1–8, 4–5, 2–7, 3–6, semifinales y final, con `h2h` y el último cruce), `rivalries` (parejas del cuadro con 3 sets o más entre ellas que no aparecen en los cruces), `newcomers` (inscritos sin sets en el hub).

`/insights/calendar` agrega `slug` a cada torneo; la portada enlaza a `/previa/{slug}`. También agrega `event` (`{name, slug, url, entrants}`, el evento presencial de singles de Ultimate con más inscritos, o `null`), y `GET /api/v1/seeding` devuelve `startgg_event_slug` de cada proyecto: con eso la página de seeding ofrece crear el seeding de un próximo torneo sin pegar el link.

## Torneos mal seedeados (Misión 17)

`TournamentView` agrega `seeding_reliable` (por defecto `true`). `PUT /api/v1/tournaments/{id}/seeding` (admin) recibe `{reliable}`; queda registrado quién lo cambió y cuándo (`seeding_flag_actor`, `seeding_flag_at`, migración 0012). En un torneo con `reliable: false` los seeds de start.gg no se usan para nada de `/insights`: no genera sorpresas (ni el emblema «David contra Goliat» ni puntos de sorpresa en el jugador del mes) ni «rindió por encima de su seed», y el resumen del torneo muestra `seed: null`. El ranking y el seeding del hub no usan esos seeds, así que no cambian. Cuando un organizador cambia la marca, los récords se recalculan al instante.

## Jugadores de afuera en la previa (Misión 18)

`GET /api/v1/insights/startgg-players/{player_id}` (id numérico de start.gg): un año de resultados de start.gg de un inscrito sin datos en el hub, para extranjeros o locales que nunca jugaron un torneo importado. Lee los sets del jugador con la misma consulta del seeding (solo lectura) y queda 6 horas en memoria. Devuelve `{player_id, tag, country (el país donde más juega), since, wins, losses (sets presenciales de Ultimate contados con las reglas de ADR-009/010), tournaments, recent (últimos 5), best (3 mejores ubicaciones), mains}`. 404 si start.gg no conoce al jugador, 502 si no responde, 422 con un id inválido. `entrants[]` de la previa agrega `startgg_player_id`.

## Logos y banners de los torneos (Misión 19)

`TournamentView` agrega `images`: `{profile, banner}` con los links de start.gg (`images.start.gg`; el hub no guarda las imágenes, solo los links). `profile` es el logo cuadrado y `banner` el banner 2:1; falta la clave si el torneo no la tiene. `null` significa que todavía no se leyó (torneos importados antes de la migración 0013). Las importaciones nuevas y las reimportaciones los traen solas.

`POST /api/v1/tournaments/images` (admin) lee de start.gg, de a 30 y solo lectura, los torneos publicados con `images: null`, del más nuevo al más viejo, y devuelve `{updated, checked, remaining}`. Un torneo sin imágenes queda como `{}` y no se vuelve a pedir. 503 sin token de start.gg, 502 si start.gg no responde.

`/insights/calendar` y la previa (`tournament.images`) traen el mismo `{profile, banner}`.

## Eventos principales y secundarios (Misión 20)

Un torneo puede tener varios eventos de singles: el principal y uno amateur, una ladder o un «pre». Solo los **principales** cuentan para el ranking, los títulos, los top 8 y el jugador del mes.

- `EventView` agrega `main` (`true` principal, `false` secundario, `null` en eventos por equipos) y `main_set` (si lo decidió un organizador).
- Mientras nadie decide (`events.main` en NULL, migración 0014), una regla lo adivina: es secundario si su nombre o el del torneo dice amateur, ladder, pre, novato, principiante, beginner o redemption, o si no es el evento de singles más grande de su juego en el torneo.
- `PUT /api/v1/events/{id}/main` (admin) recibe `{main: true | false | null}`; `null` devuelve la decisión a la regla. Queda registrado quién y cuándo, y los rankings con datos se recalculan al instante.
- **Ranking:** cuentan solo los sets de eventos importados al hub que sean principales, en torneos con «Cuenta para el ranking» marcado. Los eventos que nunca pasaron por el hub ya no cuentan. `excluded_tournaments` lista lo que quedó afuera; un evento secundario aparece como «Torneo · Evento».
- `/insights/tournaments/{id}` acepta `?event={id}`; sin él resume el evento principal. Agrega `event`, `main` y `events` (`[{id, name, main, entrants}]`, el principal primero). La imagen del top acepta el mismo `?event=`.
- Emblema nuevo `amateur` («Campeón amateur») por ganar un evento secundario de 8 o más jugadores. `best_results` agrega `event_name` y `main`, y los secundarios van después de todos los principales.

## Jugador del mes por región (Misión 21, ADR-016)

`player_of_month` de `/insights/records` pasa a ser `{month: "YYYY-MM", label, in_progress, months, regions}` con `regions: [{region: "central" | "cde", name, winner, runners}]`. `winner` es `{id, tag, mains, points, results: [{tournament, tournament_id, placement, entrants, seed, upsets, top10_wins, points}]}` (sus 3 mejores torneos) o `null` si la región no tuvo torneos; `runners` son los dos siguientes con sus puntos. `GET /api/v1/insights/player-of-month?month=YYYY-MM` devuelve lo mismo para otro mes (404 si ese mes no hubo torneos, 422 con un mes inválido). Emblema nuevo `mes` («Jugador del mes») por ganar un mes terminado.

## Prefijos y equipos (Misión 22)

start.gg trae el prefijo de cada inscripción («BG», «GO»…). Se guarda por inscripción (`tournament_participants.prefix`, migración 0015) y el prefijo de un jugador es el último que usó en sus 3 torneos más recientes. Como es texto libre (hay chistes y ofensas), **solo se muestra si un organizador lo aprobó** en `team_prefixes`:

- `team`: es un equipo, con página propia. La migración aprueba BG, RN, GO, META, LEGEND y MGK.
- `alias`: es una variante de otro equipo («G0» → GO) y se muestra con el nombre de ese equipo.
- `shown`: se muestra junto al tag, sin página.
- `hidden` o sin revisar: no se muestra nunca.

Los prefijos se comparan sin mayúsculas, espacios repetidos, barras ni corchetes («[SP]» = «sp»).

- `PlayerView` y las filas de `/insights` (récords, resumen de torneo, previa, jugador del mes, personajes) y del ranking y seeding públicos agregan `prefix` (el nombre aprobado o `null`). `PlayerDetail` agrega `team` (clave de su página).
- `GET /api/v1/teams` y `GET /api/v1/teams/{key}`: `{key, name, members: [{id, tag, ranking, wins, losses, mains}], titles, top8, ranked (en el top 20), results}` con los eventos principales del último año.
- Admin: `GET /api/v1/prefixes` lista todos los prefijos vistos (sin revisar primero) y `tournaments_to_read`; `PUT /api/v1/prefixes/{key}` recibe `{status, name, team}`; `POST /api/v1/prefixes/fetch` lee de start.gg, de a 8 torneos y solo lectura, los prefijos de los torneos importados antes de la Misión 22.

## Ranking mensual (Misión 23)

`GET /api/v1/seeding/{slug}/monthly?month=YYYY-MM` (solo rankings; público si está publicado) recalcula el ranking dos veces, sin guardar nada y con los parámetros oficiales: con los sets jugados hasta el fin de ese mes (hora de Asunción) y hasta el fin del mes anterior. Devuelve `{name, month, label, months, window_start, window_end, method, method_label, min_sets, min_events, active_days, events, sets, compared, left, rows}`. Cada fila es `{place, previous, change (positivo = subió), new (entró este mes), player_id, gamer_tag, prefix, wins, losses, sets, mains}`. `left` es cuántos estaban el mes anterior y ya no. Sin `month` usa el último mes con resultados descargados. Los meses van del inicio del ranking hasta la última descarga, sin pasar la fecha del ranking. 422 con un mes fuera del período.

La web genera la imagen en `/og/ranking/{slug}/mes?month=YYYY-MM` (PNG 1080×1350): todo el ranking en dos columnas (hasta 64 jugadores) con puesto, cambio (+ verde, − rojo, «NUEVO» dorado), ícono del main, prefijo, tag y récord; arriba los requisitos (período, torneos, mínimo de sets, método) y abajo los destacados del mes (mayor subida, quiénes entran y cuántos salen). Con `&format=wide` es horizontal (1920×1080): 3 columnas, o 4 si hay más de 60 jugadores, y entran hasta 104.

## Brackets (Misión 25)

`GET /api/v1/events/{id}/bracket` (público, solo torneos publicados; 404 si no hay sets) arma el bracket con los sets ya importados: cada set guarda en `source_result` su grupo de fase, su ronda (negativa en losers) y de qué sets vienen sus jugadores. La primera visita lee de start.gg, solo lectura, los nombres de las fases («Bracket», «Top 8», «Pools A1») y los guarda en `events.phases` (migración 0016; `{}` si el evento no tiene mapeo). Si start.gg no responde, se reintenta a los 10 minutos y mientras tanto las fases se llaman «Fase 1», «Fase 2».

`GET /api/v1/events/{id}/standings` (público, solo torneos publicados; 404 si no) devuelve `{event, reliable, sets, entrants}`: todos los inscriptos ordenados por posición final (los que no tienen posición, al final por seed). Cada fila trae `{id, name, seed, placement, prefix, members, wins, losses, games_won, games_lost, performance, upsets, eliminated_by, best_win, characters}`. Solo cuentan los sets jugados. `performance` es cuántos escalones del bracket (1, 2, 3, 4, 5, 7, 9, 13…) terminó por encima (+) o por debajo (−) de su seed; `upsets` son las victorias sorpresa y valen 0 si el torneo marcó sus seeds como poco confiables. `eliminated_by` es quien le ganó su última derrota (null para el campeón o sin posición final) y `best_win` el rival de mejor seed al que le ganó, ambos `{name, player_id, seed, score, round}`. `characters` son hasta 3 personajes usados en el evento, con sus games.

Devuelve `{event, tournament, projected: false, groups}`. Cada grupo es `{id, name, order, type, winners, losers, height}`; `winners` y `losers` son columnas `{round, label (en castellano), sets}` y cada set es `{id, round, label, row, to, status (played | dq | unresolved), completed_at, sides, games}`:

- `row`: la fila del set, a mitad de camino entre los dos sets de los que vienen sus jugadores. `to` es el set al que pasa el ganador (salteando byes), para dibujar las líneas. Los byes, los lugares vacíos y la gran final reset no jugada no se devuelven.
- `sides`: `[{tag, prefix (aprobado, el de ese torneo), id (jugador del hub), seed, score, winner, characters}]`, siempre dos y en el orden de start.gg.
- `games`: `[{number, winner (1 | 2 | null), characters: [lado 1, lado 2]}]` con lo que cargó el árbitro.

La previa (`/insights/upcoming/{slug}`) agrega `bracket`, solo con un seeding del hub publicado para ese evento (nunca con los seeds de start.gg). Se arma con el bracket vacío que start.gg ya tiene de todas las fases (con byes), leído solo lectura: cada lugar de la primera fase (la que tiene a todos los inscriptos: pools o el bracket único) dice qué número de seed va ahí, y ahí se pone a nuestro jugador con ese seed. Cada seed de las fases siguientes dice de qué pool y puesto sale (`progressionSource`): quienes salen de un pool (primero los de winners, después los de losers, cada lado por seed) ocupan esos lugares en orden. Devuelve winners y losers de cada grupo de cada fase en orden de juego, suponiendo que gana el de mejor seed (sin reset de la gran final), con `status: "projected"`; cada grupo agrega `seeded` (verdadero solo en la primera fase, donde la primera ronda sale directo del seeding). Agrega `source: "startgg"` y `later` (fases que start.gg todavía no conecta, normalmente vacío). La lectura se guarda 15 minutos y, vencida, se responde con la copia anterior mientras se renueva en segundo plano. Si start.gg todavía no armó el bracket, `source: "hub"`: el lado de winners de un bracket único según los seeds (hace falta un mínimo de 4).

`GET /api/v1/seeding/{slug}/bracket` (admin) devuelve lo mismo con el seeding actual del proyecto, publicado o no, más `published`, para que los organizadores vean los pools antes de publicar. No escribe nada en start.gg. 422 si el proyecto es un ranking, no tiene evento de start.gg o no tiene cálculo; 502 si start.gg no responde.

## En vivo (Misión 27)

Solo lectura de start.gg y sin guardar nada: lo oficial sigue siendo la importación.

`GET /api/v1/live` lista los torneos presenciales de Paraguay con singles de Ultimate que ya empezaron y siguen en curso, o que empezaron hace menos de 36 horas: `{items: [{name, slug, url, starts_at, city, images, active}]}`. Se guarda 2 minutos.

`GET /api/v1/live/{slug}?event={id de start.gg}` responde solo para torneos de esa lista (404 en otro caso, para que nadie gaste el token con torneos cualquiera). Sin `event` usa el evento principal. Todos los visitantes comparten una lectura de 60 segundos; si start.gg falla se devuelve la última con `stale: true`, y 502 si no hay ninguna.

Devuelve `{tournament, events, event, final, top, projected: false, groups, current, updated_at}`. `groups` tiene el formato de `/events/{id}/bracket`, con todos los sets de las fases ya alcanzadas y `status` que puede ser `played`, `dq`, `live` (en juego o llamado a un setup) o `pending`. `current` es el grupo a abrir: donde se está jugando o, si no, el último con resultados. `top` son hasta 16 filas `{placement, tag, prefix, id, seed, mains}` con los personajes usados en el torneo o, si no se cargaron, los mains del hub.

`final` es verdadero cuando start.gg cerró el evento o cuando ya se decidió la gran final (la ganó quien venía de winners, o se jugó el reset), aunque start.gg todavía no lo haya cerrado.

La web muestra un aviso en la portada y la página `/en-vivo/{slug}`, que se actualiza cada minuto. Los admins descargan el top desde `/og/en-vivo/{slug}?event=`, marcado «parcial» mientras `final` sea falso.

## Imagen del jugador del mes (Misión 28)

Cada resultado de `player_of_month` agrega `wins`: hasta 3 jugadores vencidos con mejor seed, `[{tag, seed}]`, de la mayor sorpresa a la menor y sin repetir. La web genera en `/og/jugador-del-mes?month=YYYY-MM` (sin mes, el último) un PNG de 1080×1350 con un panel por región: render del main, prefijo, tag, puntos, qué hizo en cada torneo y quiénes le siguen. Si los invitados de otro país cambian su puesto, dice «1.º entre los locales» y, aparte, «5.º de 103 en general»; si cambian su seed, muestra los dos. Los admins lo descargan y pueden reemplazar el render por una imagen propia, igual que en las otras imágenes.

## Seeding por pools (Misión 29)

Solo admins y solo seedings de un evento de start.gg. start.gg decide en qué pool cae cada número de seed cuando arma la fase, así que el hub lee ese mapa (solo lectura, guardado 2 minutos) y pone ahí su propio seeding. Nada se escribe en start.gg.

- `GET /api/v1/seeding/{slug}/pools?fresh=true` devuelve `{phase, pools, outside, warnings, missing, startgg_seeded}`. Cada pool es `{id, name, players, top20, rating}`: jugadores en su orden dentro del pool (`{seed, pool_seed, player_id, tag, prefix, mains, rating, ranking, startgg_seed}`), cuántos del top 20 del ranking publicado tiene y su rating medio. `warnings` lista los cruces de primera ronda entre compañeros de equipo (prefijos aprobados) y las revanchas de los últimos 45 días. `missing` son inscriptos de start.gg que el hub todavía no bajó; `outside`, jugadores del hub sin lugar en start.gg. `fresh=true` vuelve a leer start.gg.
- `POST /api/v1/seeding/{slug}/pools/swap` con `{a, b}` (ids de start.gg) intercambia los seeds de dos jugadores, y con eso sus lugares en los pools, como dos ajustes manuales con motivo «Pools: cambia de lugar con …».
- `POST /api/v1/seeding/{slug}/pools/adopt` copia el orden cargado en start.gg como ajustes manuales y reemplaza los anteriores. Los jugadores que ya no figuran inscriptos van al final. Devuelve `{placed, missing, not_signed_up}`; con `missing` el orden queda corrido hasta bajar datos nuevos y volver a traerlo.

La web lo muestra en el panel del seeding como «Armar por pools»: tocar un jugador y después otro los intercambia.

## Subir el seeding a start.gg (Misión 30, ADR-019)

La única escritura del hub en start.gg. Admin y seedings de un evento de start.gg; se escribe en la primera fase (la que tiene a todos los inscriptos).

- `GET /api/v1/seeding/{slug}/startgg` lee start.gg y devuelve `{enabled, phase, confirm_text, changes: [{tag, before, after}], unchanged, not_seeded, not_on_startgg, digest}`. `enabled` refleja `STARTGG_SEEDING_WRITES`.
- `POST /api/v1/seeding/{slug}/startgg` con `{digest, confirm}` escribe y vuelve a leer start.gg. 409 si está apagado, si `confirm` no es el slug, si algún inscripto de start.gg no tiene seed en el hub, si no hay cambios o si el `digest` ya no coincide (algo cambió desde la revisión). 502 si start.gg rechaza el cambio. Devuelve `{phase, changed, verified, wrong}` y queda en el registro como `push_startgg`.

## Imágenes del seeding en lista (Misión 31)

Solo admins, para seedings publicados o no: las rutas reenvían la clave del organizador a la API.

- `POST /og/seeding/{slug}/lista?top=32` (4 a 64): PNG de 1080×1350 con los primeros seeds en dos columnas.
- `POST /og/seeding/{slug}/pools`: PNG de 1920×1080 con cada pool de start.gg en su columna (usa `/seeding/{slug}/pools`).

Cada fila lleva seed, bandera del circuito donde más compite el jugador (flagcdn.com; «ONLINE» si compite sobre todo online), ícono del main, prefijo aprobado y tag. Para esto la vista de organizador del seeding agrega `prefix` a cada fila y la de pools agrega `circuit`.

## Banderas de los jugadores (Misión 32)

La bandera de las imágenes del seeding era el circuito donde más compite cada jugador, y los que juegan sobre todo online no tenían. Ahora los organizadores pueden elegirla por jugador de start.gg; vale para todos los seedings (`player_countries`, migración 0017).

- `PUT /api/v1/seeding/countries/{id de start.gg}` (admin) con `{country: "PY" | null}` (dos letras); `null` la borra y vuelve la del circuito.
- Las filas de la vista de organizador del seeding y de `/pools` agregan `country` (la elegida, si no el circuito cuando es un país) y `country_chosen`.
- `GET /api/v1/seeding/countries` (admin) lista a cada jugador del hub con ID de start.gg: `player_id`, `startgg_player_id`, `tag`, `country` (la bandera elegida o `null`), `foreign`, `profile_country` (el país que puso en su perfil de start.gg, si algún seeding lo leyó, solo como pista), `tournaments` y `last_tournament`. Se puede filtrar con `q` (tag), `tournament` (id del torneo) y `show` (`all`, `foreign`, `chosen` o `unset`), y pagina con `page` y `page_size` (hasta 200). La respuesta agrega `total`, `home` y `foreign`. La página `/admin/nacionalidades` lo usa junto con el `PUT` de arriba.
- Una bandera elegida de otro país deja al jugador fuera del ranking, del jugador del mes, de los logros y de los récords (ADR-024). En el ranking aparece con `missing: ["foreign"]`, y el endpoint recalcula los rankings afectados. Cada resultado del jugador del mes trae `placement` y `seed` contados entre los locales, y `overall_placement` y `overall_seed` con los números del bracket.

## Partidas en vivo (Misión 33)

- Los sets de `/live/{slug}` agregan `best_of` (del nombre de la fase, «Pools (BO3)»; si no, 5 con un marcador de 3 y 3 con un set terminado 2–x; `null` si no se sabe: el `totalGames` de start.gg dice 5 incluso en pools BO3), `station` (número de setup), `stream` (`{name, source}` o `null`) y en cada lado `main` (el último personaje que usó en el set o, si no hay, su main en el hub). `status` distingue `called` (llamados a un setup, estado 6) de `live` (en juego, estado 2).
- `GET /api/v1/live/matches` junta los sets `live` y después los `called` (por setup) de todos los torneos en curso, con `{id, tournament, slug, group, round, status, best_of, station, stream, sides}`; hasta 8 en `items` y el total en `total`. Usa la misma lectura de 60 segundos que la página en vivo; un torneo que falla no oculta a los demás.

La portada muestra «Partidas en vivo» solo cuando hay alguna, y se actualiza cada minuto.

## Prode (Misión SH-PRODE-01, ADR-020)

### Cuentas (Misión SH-AUTH-01, ADR-021)

El ingreso con start.gg se retiró: `/api/v1/auth/startgg/*` ya no existe (404). Toda escritura con cookie exige `X-Requested-With: smashhub` (403 sin él). Los errores traen `detail` en español.

- `GET /api/v1/auth/me` → `{user: {id, username, display_name, name, role, email, player: {id, tag} | null} | null, legacy_admin_key}`.
- `POST /api/v1/auth/register` (201) `{username, email, password, display_name?}` → como `/me` y fija `sh_session`. 409 si el usuario o el correo existen, 422 si el formato o la contraseña no sirven (o si se manda cualquier otro campo, como `role`), 429 con más de 20 intentos de registro por hora desde una dirección.
- `POST /api/v1/auth/login` `{login, password}` (usuario o correo) → como `/me` y fija una sesión nueva. 401 con un mensaje único para usuario inexistente o contraseña incorrecta, 403 si la cuenta está desactivada, 429 con `Retry-After` mientras dure una espera progresiva (por dirección y cuenta tras 5 fallos, hasta 15 min; por cuenta tras 20 fallos, como máximo 60 s; por dirección tras 30 fallos). Ninguna cuenta queda bloqueada.
- `POST /api/v1/auth/logout` (204) revoca esa sesión.
- `PUT /api/v1/auth/me` `{display_name}`.
- `PUT /api/v1/auth/password` `{current_password, new_password}` → `{closed_sessions}` (cierra las demás). 403 si la actual no coincide.
- `GET /api/v1/auth/sessions` → `{open}`; `POST /api/v1/auth/sessions/revoke-others` → `{closed_sessions}`.
- `POST /api/v1/auth/password/reset` (204, `Cache-Control: no-store`) `{token, password}` con el token de un enlace emitido por un superadmin → cambia la contraseña y cierra todas las sesiones. 400 si el token no existe, venció, ya se usó o quien lo emitió dejó de ser superadmin; 422 si la contraseña no sirve (el enlace sigue valiendo); 429 con `Retry-After` tras 10 tokens inválidos desde una dirección. No hay recuperación por correo.

### Vinculación con fichas de jugador

Con sesión de cualquier rol:

- `GET /api/v1/links/players?q=<tag>` (2+ caracteres) → `[{id, tag, linked}]`, hasta 20.
- `GET /api/v1/links/mine` → `{player, requests: [{id, player, status, code, evidence, created_at, reviewed_at, review_note}]}`.
- `POST /api/v1/links/requests` (201) `{player_id, evidence}` (10+ caracteres) → como `/mine`. 409 si la cuenta ya está vinculada, la ficha está tomada o ya hay una solicitud pendiente.
- `DELETE /api/v1/links/requests/{id}` cancela la propia pendiente.

### Administración (sesión con rol; la clave compartida no sirve aquí)

Administrador o superadministrador:

- `GET /api/v1/admin/users?q=&role=` → `[{id, username, display_name, role, email, disabled, can_sign_in, created_at, last_login_at, player}]`; `email` es `null` salvo para superadmins.
- `GET /api/v1/admin/players?q=` → como `/links/players`.
- `GET /api/v1/admin/link-requests?status=pending` → solicitudes con `user` y `reviewed_by`.
- `POST /api/v1/admin/link-requests/{id}/approve` `{verification}` (10+ caracteres) y `POST .../reject` `{note}` (5+). 403 sobre la propia cuenta, 409 si ya fue revisada o hay conflicto.
- `GET /api/v1/admin/links?q=` → `[{id, user, player, method, verification, linked_by, linked_at}]` activas.
- `POST /api/v1/admin/links` (201) `{user_id, player_id, verification, replace?, reason?}`. 409 si la cuenta o la ficha ya tienen vinculación, salvo `replace: true` con `reason` (10+), que cierra las anteriores con ese motivo. 403 sobre la propia cuenta.
- `POST /api/v1/admin/links/{id}/unlink` `{reason}` (5+).

Solo superadministrador:

- `PUT /api/v1/admin/users/{id}/role` `{role: user | admin | superadmin}`. 403 sobre sí mismo; 409 si dejaría sin superadmins activos. Cierra las sesiones de esa cuenta.
- `PUT /api/v1/admin/users/{id}/status` `{disabled, reason}` (motivo 5+ para desactivar). Desactivar cierra sus sesiones.
- `POST /api/v1/admin/users/{id}/sessions/revoke` → `{closed_sessions}`.
- `POST /api/v1/admin/users/{id}/password-reset` → `{url, expires_at}` con `Cache-Control: no-store`: enlace de un solo uso por 24 h; se muestra una vez y la auditoría no guarda el token. Invalida el enlace anterior de esa cuenta. 409 si la cuenta está desactivada o no puede ingresar con contraseña.
- `GET /api/v1/admin/status` → cuentas por rol, estado de la clave compartida (`configured`, `active`, `expires_at`, `last_used_at`).
- `GET /api/v1/admin/audit?limit=&action=` → `[{at, action, actor, target, details}]`.

### Lectura pública

- `GET /api/v1/prode` → `{contests: [{id, tournament_slug, name, status, locks_at, participants}], leaderboard: [{rank, user_id, name, points, contests, precision}]}`. El ranking suma los concursos `settled`; `precision` es el porcentaje de aciertos sobre lo pronosticado.
- `GET /api/v1/prode/tournaments/{slug}` → el concurso (404 si no hay) con `{id, tournament_slug, name, event_name, status (open | locked | settled), locks_at, settled_at, rules, participants, candidates: [{startgg_player_id, tag, prefix, seed, id, withdrawn}], mine: {champion, runner_up, top8}, results, ranking}`. Mientras está abierto, cierra solo al llegar `locks_at` y sincroniza los inscriptos con start.gg (la previa, 15 min). `ranking` (`{rank, user_id, name, points, exact_hits, hits, picks}`) aparece recién al cerrar; `picks` son los pronósticos de esa persona.
- `GET /api/v1/prode/users/{id}` → `{id, name, player_id, points, contests, precision, achievements, history}`.
- `GET /api/v1/prode/users/{id}`: `player_id` es la ficha de su vinculación activa (o `null`). Las cuentas desactivadas responden 404.
- `GET /api/v1/prode/players/{player_id}/achievements` → `{user_id, achievements}` de la cuenta vinculada a esa ficha (vacío si no hay).
- Cada logro es `{kind, title, detail, rare, contest, tournament_slug, at}`.

### Escrituras

- `PUT /api/v1/prode/contests/{id}/picks` (cookie `sh_session` de cualquier cuenta y `X-Requested-With: smashhub`) con `{champion, runner_up, top8: [≤ 8]}` (IDs de jugador de start.gg). Responde 401 sin sesión, 403 sin el encabezado, 409 si cerró y 422 si alguien no está inscripto, si campeón y subcampeón son la misma persona o si hay más de 8. Devuelve el concurso actualizado.
- Organizadores (sesión `admin`/`superadmin`, o la clave compartida mientras dure la transición; ADR-021):
  - `POST /api/v1/prode/tournaments/{slug}` (201) abre el Prode del evento de singles de la previa.
  - `POST /api/v1/prode/contests/{id}/lock` lo cierra.
  - `POST /api/v1/prode/contests/{id}/reopen` lo reabre, con `{locks_at}` opcional.
  - `POST /api/v1/prode/contests/{id}/void` lo anula.
  - `POST /api/v1/prode/contests/{id}/settle` liquida con las posiciones finales de start.gg (409 si todavía no hay campeón y Top 8 finales; 502 si start.gg no responde). Se puede repetir.

## Logros (SH-ACH-01, ADR-023)

Prefijo `/api/v1/achievements`. Leer nunca evalúa ni consulta start.gg.

| Ruta | Acceso | Contenido |
| --- | --- | --- |
| `GET /catalog` | Público; con sesión revela los secretos propios | `categories`, `rarities`, `universes`, `collections` (avance y si está activa), `progress` (con sesión) y `achievements`: catálogo con `stats` (`holders`, `universe`, `percent` o null, `label`, `note`, `first`), `available`, `mine` y `revealed`. |
| `GET /{id}` | Público | El logro con sus estadísticas, `recent` (últimos poseedores públicos) y `my_awards` (con sesión). 404 si no existe. |
| `GET /players/{id}` | Público | `showcase` (`automatic`, `items`), `achievements` y `prode` (sin ocultos), `states` (Líder, Nuevo, Especialista, Camaleón, en vivo), `progress` y `collections`. |
| `GET /users/{id}` | Público | Lo mismo para una cuenta (perfil del Prode). |
| `GET /me` | Cuenta | Sus logros, también los ocultos, y su vitrina. |
| `PUT /me/showcase` | Cuenta + `X-Requested-With` | `{items: [{source, achievement_id}]}`: hasta 3, propios y sin repetir. |
| `PUT /me/visibility` | Cuenta + `X-Requested-With` | `{source, achievement_id, hidden}`. |
| `GET /admin/status` | Admin | Configuración, conteos del catálogo y de logros, personas de referencia y últimas corridas. |
| `POST /admin/recalculate` | Admin | 202; 409 si ya hay una corrida. |
| `PUT /admin/subjects/{spike\|vbash}` | Superadmin | `{startgg_player_id, consent, active}`; 422 si el ID no es un jugador del hub o si se activa sin consentimiento. |
| `GET /admin/grants`, `POST /admin/grants`, `POST /admin/grants/{id}/revoke` | Admin | Logros manuales con motivo público (mínimo 5 caracteres); 422 si el logro no es manual; 409 si ya lo tiene o la colección está inactiva. |

Compatibilidad: `GET /insights/players/{id}` mantiene `badges` (`id`, `name`, `why`), y ahora «Campeón» aparece junto a «Coleccionista de trofeos». `GET /prode/users/{id}` y `GET /prode/players/{id}/achievements` mantienen su forma, pero omiten los logros revocados u ocultos.

## Imágenes para redes de un torneo (SH-SOCIAL-01)

`GET /api/v1/insights/tournaments/{id}/social` es público y acepta `?event={id}`. Sin `event`, usa el evento principal. Devuelve 404 si el torneo no existe, no está publicado o no tiene resultados de singles. Es solo lectura y no consulta start.gg.

| Campo | Contenido |
| --- | --- |
| `tournament` | `{id, name, slug, starts_at, city, images}` |
| `summary` | Lo mismo que `/insights/tournaments/{id}` con `limit=8`. |
| `champion`, `champion_path` | El campeón y cada uno de sus sets en orden: `{opponent, won, score, round, losers, factor}`. `score` va desde el lado del campeón, por ejemplo `"1-3"`. |
| `grand_final` | Sets con ronda «Grand Final» (y su reset). Cada set es `{winner, loser, score, round, factor, comeback, games}`, y `games` es `[{winner, loser, won}]` con el personaje de cada lado y si el ganador del set ganó ese game. |
| `upsets`, `close_sets` | Hasta 6 sorpresas, de la mayor a la menor, y hasta 6 sets que llegaron al último game (un 3-2 antes que un 2-1). |
| `over`, `under` | Hasta 6 jugadores que terminaron por encima o por debajo de su seed: `{seed, placement, tiers}`. |
| `numbers` | `entrants`, `sets`, `games`, `full_length`, `sweeps`, `comebacks`, `upsets`, `biggest_upset`, `characters` y `top_character`. |
| `characters` | `{games, coverage, items}` con los 8 personajes más usados: `{character, games, share, win_rate, players}`. `coverage` es el % de los games del torneo que tienen personajes reportados. |
| `newcomers` | `debuts` (primer torneo en el hub, hasta 8), `debut_count` y `returns` (sin jugar 180 días o más, con `days`). Solo cuenta a los locales (ADR-024). |
| `rivalries` | Hasta 3 pares de locales con 2 o más sets entre ellos antes del torneo: `before`, `here` (sus sets en el torneo) y `after`. |
| `ranking` | Cuánto movió el ranking oficial publicado: `{slug, name, up, down, entered}`, calculado con y sin los sets del torneo hasta su cierre. Es `null` si el torneo no cuenta para ese ranking o queda fuera de su período. El cálculo se guarda 10 minutos. |
| `achievements` | Logros de jugadores ganados en el torneo, activos y no ocultos, del más raro al más común: `{id, name, description, rarity, rarity_name, players}`. |
| `prode` | Tabla final del Prode liquidado del torneo: `{name, participants, champion, champion_hits, ranking}`, o `null`. |

`ranking`, `achievements` y `prode` solo se completan para el evento principal. Cada jugador de la respuesta trae `mains` (con el traje elegido) y `prefix`.

La web genera las imágenes en `/og/tournament/{id}/{imagen}`, con `imagen` igual a `podio`, `campeon`, `final`, `sorpresas`, `seeds`, `peleados`, `numeros`, `personajes`, `debutantes`, `ranking`, `logros`, `prode` o `rivalidad`. El encabezado lleva el logo del torneo a la derecha y su banner de start.gg, apenas desenfocado y oscurecido, de fondo (sin banner, los colores del logo); lo mismo en `/og/tournament/{id}`. `?logo=0` oculta el logo del torneo. El servidor web solo descarga imágenes `https` de `*.start.gg` (hasta 20 MB y 8 s); si no puede leerlas, la imagen sale sin ellas. Acepta `?format=portrait` (1080×1350, por defecto), `square` (1080×1080), `story` (1080×1920) o `wide` (1920×1080), además de `?event=` y, solo para `seeds`, `?under=1`. Cuando una imagen no tiene datos, responde 404 con el motivo en texto. Los administradores las ven y descargan desde «Imágenes para redes», en la página del torneo.
