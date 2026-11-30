# SH-PRODE-LIVE-01 — Auditoría del Prode por sets en vivo

Fecha: 13/11/2026. Tipo: investigación, sin implementación. Base auditada: `main` en `15fd09c`.

## Resumen

**Escenario D: el Prode por sets solo se planificó.** Está descrito como «fase 2» en el análisis del Prode ([docs/architecture/prode.md](../architecture/prode.md), §3.5, §4 y §8), y [ADR-020](../adr/ADR-020.md) lo posterga de forma explícita: *«Los pronósticos por set (fase 2) quedan para más adelante»*. No hay tablas, endpoints, pantallas ni pruebas de pronósticos por set en `main`, en ninguna otra rama local o remota ni en producción.

Lo que sí existe y se puede reutilizar es la base: la lectura en vivo de start.gg con el estado de cada set, la copia local de sets (SH-SYNC-01) y el Prode por torneo, que ya tiene cuentas, cierre, liquidación, ranking y auditoría.

## 1. Inventario funcional

| Funcionalidad | Estado | Evidencia en código | Disponible en producción |
|---|---|---|---|
| Obtener sets desde start.gg | **Implementado** (para mostrar, no para pronosticar) | En vivo: `app/live/service.py` `fetch` + `graphql/live_sets.graphql`. Copia local: `app/sync/store.py` `sets` + tabla `startgg_sets` (migración `0022`). | Sí. `/api/v1/live` y `/api/v1/live/matches` responden 200 (hoy vacíos: no hay torneos en curso). La previa de Center Stage sale de la copia local (`startgg.source = "local"`). |
| Mostrar enfrentamientos | **Implementado** (solo lectura) | `/en-vivo/[slug]` (`components/live.tsx`, `bracket.tsx`); sets en juego en el inicio (`LiveMatches`); bracket proyectado en la previa (`brackets.service.projection`). | Sí, como visualización. No hay ningún botón para elegir un ganador. |
| Pronosticar ganador | **Ausente** | `ProdeQuestion` es única por `(contest_id, kind)` y `engine.KINDS = ("champion", "runner_up", "top8")`. No existe `set_winner` ni `set_score` en el código ni en las migraciones. | No. El contrato OpenAPI de producción (114 rutas) no tiene ninguna ruta de pronóstico por set. |
| Bloquear predicciones | **Parcial** (solo por torneo) | `service.closed` y `lock_if_due` con `locks_at` del concurso, hora de la base (`func.now()`) y cierre manual (`/lock`, `/locks-at`). No hay cierre por set ni por ronda. | El cierre por torneo sí: Center Stage cierra `2026-11-14T19:00:00+00:00`. |
| Sincronizar resultados | **Parcial** | El estado de cada set (`state`, `winnerId`, marcador) se lee cada 60 s en vivo y se copia cada 3 min a `startgg_sets` en el tramo «en curso». **Ningún proceso conecta esos resultados con el Prode.** El Prode por torneo liquida con `standings` finales (`_final_placements`), y solo cuando un administrador lo pide. | La lectura en vivo, sí. La copia local tiene un indicio de estar activa (Center Stage sincronizado a las 12:32 UTC, 28 min antes de la consulta), pero no se pudo confirmar `STARTGG_SYNC_ENABLED`, porque no hay acceso a App Platform. |
| Liquidar puntos | **Ausente** para sets (existe para el torneo) | `prode/engine.py` `score` y `service.settle`: campeón 10, subcampeón 7, Top 8 2 por acierto. No hay reglas ni puntos por set. | Solo el Prode por torneo (Center Stage: `open`, 8 participantes, sin liquidar). |
| Ranking por sets | **Ausente** | `prode_scores` es un ranking por concurso. No hay ranking de sets ni temporadas. | No. |
| Actualización en vivo | **Parcial** | La web consulta de nuevo cada 60 s (`REFRESH_MS = 60_000` en `live.tsx`), sobre una lectura compartida de start.gg cacheada 60 s (`LIVE_SECONDS`). No hay WebSocket ni SSE. La pestaña del Prode no se actualiza sola. | La página en vivo, sí. No hay nada en vivo que pronosticar. |

## 2. Arquitectura existente (solo lo que existe)

```
start.gg ──(live_sets, cada 60 s, sin guardar)──► app/live ──► /api/v1/live/{slug} ──► /en-vivo/[slug] (consulta cada 60 s)
start.gg ──(sync_phase_group_sets, 3 min a 6 h según el tramo)──► startgg_sets ──► previa / bracket proyectado
start.gg ──(standings finales, al pedirlo un admin)──► prode.settle ──► prode_scores / prode_achievements
Usuario ──► PUT /prode/contests/{id}/picks (campeón, subcampeón, Top 8) ──► prode_predictions + historial
```

**El tramo «set → pronóstico → resultado del set → puntos» no existe.** Las dos lecturas de sets (en vivo y copia local) no tienen ningún consumidor en el Prode.

### Detalle de la integración con start.gg (punto A)

- **Torneos, eventos, inscriptos, fases y pools:** sincronización en segundo plano (`app/sync/service.py` `tick`, `scheduler.py`) con frecuencia según el tramo: lejano 6 h, semana 30 min, día 10 min, en curso 3 min, terminado diario por 3 días. Encendido con `STARTGG_SYNC_ENABLED`, que el spec del repo declara en `"false"`. También hay sincronización manual desde `/admin` (`POST /api/v1/sync/...`), que funciona aunque esté apagada.
- **Sets pendientes, en curso y terminados:** `status_of` traduce `state` a `pending`, `called` (6), `live` (2), `played` (3) o `dq` (3 con marcador -1). La copia local guarda `state`, `winner_entrant_id`, `display_score`, `completed_at` y los slots.
- **`startedAt` no se pide** ni en `live_sets.graphql` ni en `sync_phase_group_sets.graphql`. El diseño contaba con él como segunda barrera contra votos tardíos. Solo lo piden las consultas de importación y de seeding.
- **Demora de start.gg:** el en vivo sirve la última lectura marcada `stale` si start.gg falla, y la copia local nunca borra por respuestas parciales (`empty_sets_kept`). Si start.gg tarda en reflejar un resultado, el hub lo ve tarde: hasta 60 s más lo que tarde start.gg en vivo, y hasta 3 min en la copia.
- **Identidad de los sets:** la clave es el ID de start.gg (`startgg_sets.id`, texto de hasta 60 caracteres). **Antes de que arranque el bracket esos IDs son provisorios**: el bracket de la previa de Center Stage tiene hoy 180 IDs como `preview_3408751_1_1`. Al empezar, start.gg los reemplaza: la sincronización retira las filas viejas (`active = false`) y crea las nuevas. Por eso un pronóstico anclado al ID de un set se perdería.
- **DQ, bye y sets sin rival:** el DQ se detecta (`dq`). Los byes y el reset no jugado se ocultan (`shown`). Los sets sin los dos jugadores se muestran vacíos. Un cambio de bracket aparece como sets retirados y creados en la copia local. No hay ningún tratamiento de pronósticos para estos casos, porque no hay pronósticos por set.

### Prode por torneo (lo que sí existe, para no duplicarlo)

- **Tablas** (`0018`, `0024`): `prode_contests`, `prode_candidates`, `prode_questions`, `prode_predictions`, `prode_prediction_history` (solo inserción), `prode_scores`, `prode_achievements` y `prode_audit_entries`.
- **Endpoints:** `GET /prode`, `GET /prode/tournaments/{slug}`, `PUT /prode/contests/{id}/picks` (con sesión), `GET /prode/users/{id}`; de administración: crear, `lock`, `locks-at`, `reopen`, `void`, `settle`.
- **Permisos:** se pronostica con sesión (`SignedUser`) y se administra con `Admin`. Hay modificación hasta el cierre, con historial. El rechazo después del cierre usa la hora de la base.
- **Web:** pestaña «Prode» en la previa (`tournament-preview.tsx` → `ProdeTab`), `/prode` en la navegación (`lib/modules.ts`) y `/prode/u/[id]`.
- **Liquidación:** manual, idempotente. Los puntajes se reconstruyen y los logros se concilian sin duplicarse (SH-ACH-01). Una corrección se resuelve volviendo a liquidar.

## 3. Pruebas ejecutadas

PostgreSQL 17.7 efímero en memoria (contenedor descartable en un puerto aparte; no se tocó ninguna base real).

| Suite | Resultado |
|---|---|
| `tests/test_prode.py`, `test_live.py`, `test_sync.py`, `test_startgg.py`, `test_brackets.py` | **126 aprobadas**, 0 fallidas (48,7 s). |

Lo que cubren y es relevante: estados de set en vivo y marcadores parciales, DQ, reset no usado, final decidida, mejor de 3 o de 5, lectura que falla y conserva la anterior, sets en juego en el inicio, copia local de sets y retiro sin borrar, y cierre, guardado y liquidación del Prode por torneo. **No hay pruebas de pronósticos por set, porque no existe código que probar.**

No se hicieron pruebas con datos reales de Center Stage más allá de lecturas públicas: el torneo empieza el 14/11 y no se registraron pronósticos.

## 4. Verificación en producción (solo lectura)

Consultas GET públicas el 13/11/2026 ~13:00 UTC a `smash-hub-app-d4eh4.ondigitalocean.app`:

| Consulta | Resultado |
|---|---|
| `GET /api/openapi.json` | 200, 114 rutas. Prode: solo las 10 rutas del Prode por torneo. Ninguna de sets. |
| `GET /api/v1/live`, `/live/matches` | 200, `items: []` (no hay torneos en curso). |
| `GET /api/v1/prode/tournaments/center-stage-2026-1` | `open`, 8 participantes, 91 candidatos, `rules = {champion: 10, runner_up: 7, top8: 2}`, `locks_at = 2026-11-14T19:00:00+00:00`. |
| `GET /api/v1/insights/upcoming/center-stage-2026-1` | `startgg.source = "local"`, `synced_at = 12:32 UTC`. El bracket tiene 180 IDs de set `preview_…`. |

**Sin acceso:** App Platform (variables reales de entorno, logs) y la base. Por eso no está confirmado si `STARTGG_SYNC_ENABLED` está encendida, aunque la sincronización reciente lo sugiere.

**Observaciones ajenas a esta misión:**
- `GET /api/v1/achievements/catalog` responde 200: SH-ACH-01 ya figura publicado, a diferencia de lo registrado en [sh-ach-01.md §8.4](sh-ach-01.md).
- El cierre de Center Stage sigue a las 19:00 UTC (16:00 en Asunción), como en la observación de SH-ACH-01 §8.1.

## 5. Brechas

### Bloqueantes para usar el Prode por sets
1. **Modelo de datos:** `prode_questions` admite una sola pregunta por `kind` en cada concurso. Falta una pregunta por set con su clave estable, su cierre y su estado (migración aditiva).
2. **Clave estable del set:** los IDs de start.gg cambian al arrancar el bracket (`preview_…` → real). Hay que anclar cada pregunta a una clave estable (grupo, ronda y los dos jugadores, como dice el §4 del análisis) o abrir solo sets con ID real y los dos inscriptos definidos.
3. **Cierre por set o por ronda:** no existe. Hay que cerrarlo con el estado observado (`called` o `live`) y una barrera en la base.
4. **Barrera contra votos tardíos:** las consultas no piden `startedAt`. Hay que agregarlo a `live_sets.graphql` (y a la copia local, si se usa) para anular lo guardado después del inicio.
5. **Liquidación por set:** falta el gancho que tome `winnerId` y el estado de cada set (`played`, `dq`) y liquide, anule o recalcule.
6. **API y web:** faltan los endpoints para listar sets pronosticables y guardar el voto, y la interfaz para elegir el ganador en el bracket o la lista.

### Mejoras importantes
- Reglas de puntos por set dentro de `contest.rules` (el diseño propone 2 por ganador y +2 por resultado exacto), con un ranking del día y sin mezclarse con el ranking del torneo, o mezclado según se decida.
- Anulación automática si cambian los jugadores del set, si hay DQ o si es un bye.
- Liquidación provisoria en vivo (la «fase 2» la ponía en `live.reading`) y oficial al importar.
- Consultar de nuevo la pestaña de sets cada 60 s, como el en vivo.
- Pruebas para cierre, voto tardío, cambio de ID, DQ y corrección de resultados.

### Mejoras opcionales
- Resultado exacto del set (depende de `best_of`, que se deduce y no es del todo fiable).
- Preguntas destacadas: Winners Final, Losers Final y Grand Final con reset.
- Ranking acumulado por temporada, logros por sets e imagen OG.

## 6. Recomendación

**Escenario D.** Solo hay diseño (fase 2), postergado por ADR-020. Antes de implementar hay que decidir las preguntas abiertas del análisis (§7 de `prode.md`): cierre por set o por ronda, si los inscriptos pueden pronosticar sus propios sets, puntos y si se suma al ranking del torneo.

**Siguiente misión propuesta (pequeña, reutilizando lo existente): SH-PRODE-SETS-01, «Ganador de set, por ronda, solo con sets reales».**
- Reutilizar `ProdeContest`, `ProdePrediction`, `ProdePredictionHistory`, la auditoría y las cuentas. Migración aditiva: una tabla de preguntas por set (o quitar la unicidad de `kind` agregando una clave de sujeto), con `locks_at` y `locked_at` propios.
- Abrir solo sets con ID real de start.gg y los dos inscriptos definidos. Clave estable: grupo, ronda y los dos IDs de jugador de start.gg. Si cambian, se anula.
- Cierre por ronda, cuando la lectura en vivo ve el primer set `called` o `live`, más un rechazo con la hora de la base. Agregar `startedAt` a `live_sets.graphql` para anular lo guardado tarde.
- Liquidar desde la lectura en vivo existente (sin pedidos nuevos a start.gg): `played` liquida y `dq` o bye anulan, con un recálculo idempotente.
- Ganador del set solamente, 2 puntos, con un ranking propio del concurso. Sin resultado exacto en esta primera versión.
- Web: una sección «Sets» en la pestaña del Prode, que se consulta cada 60 s, con botones grandes para el celular.
- Detrás de una variable apagada por defecto (por ejemplo `PRODE_SETS_ENABLED=false`).

Por la fecha, no llega para Center Stage (14/11) con pruebas suficientes. Conviene apuntar al torneo siguiente.

## 7. Restricciones respetadas

No se modificó código, lógica del Prode, datos, migraciones ni variables de producción. No se hizo push ni despliegue. Solo se agregó este informe. En producción solo se hicieron consultas GET públicas.
