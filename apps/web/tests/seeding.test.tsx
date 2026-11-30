import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { AdminPanel } from "../src/components/admin-panel";
import { setMe } from "../src/lib/session";
import { SeedingBoard } from "../src/components/seeding-board";
import type {
  PublicSeedingView,
  SeedingRow,
  SeedingView,
} from "../src/lib/api";

function signIn() {
  sessionStorage.setItem(
    "seeding-admin",
    JSON.stringify({ key: "secret-key", name: "Org" }),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function row(seed: number, tag: string, extra: Partial<SeedingRow> = {}) {
  return {
    seed,
    seed_algorithm: seed,
    player_id: String(seed),
    gamer_tag: tag,
    rating: 1800 - seed,
    rd: 60,
    conservative: 1680 - seed,
    placement_score: 4.5,
    best_placements: [],
    wins: 10,
    losses: 2,
    sets: 12,
    offline_sets: 12,
    events: 4,
    offline_events: 4,
    last_event: "2026-10-11",
    main_circuit: "PY",
    circuits: { PY: 12 },
    confidence: "alta",
    combined: 0.9,
    rank_conservative: seed,
    rank_placement: seed,
    merged_sets: 0,
    elo: 1600 - seed,
    bradley_terry: 1700 + seed,
    points: 50,
    win_rate: 83.3,
    wilson: 55.2,
    eligible: true,
    scores: { combined: 0.9, elo: 1600 - seed, bradley_terry: 1700 + seed },
    // Bradley-Terry reverses the order, to check the preview.
    ranks: { combined: seed, elo: seed, bradley_terry: 3 - seed },
    reasons_by_method: {
      combined: [`Razón de ${tag}`],
      bradley_terry: [`BT de ${tag}`],
    },
    flags: [],
    reasons: [`Razón de ${tag}`],
    override: null,
    ...extra,
  } satisfies SeedingRow;
}

const view: SeedingView = {
  slug: "cs",
  name: "Center Stage",
  kind: "seeding",
  country_code: null,
  published: true,
  method: "combined",
  methods: [
    { id: "combined", label: "Combinado", description: "Mezcla" },
    { id: "elo", label: "Elo", description: "Clásico" },
    {
      id: "bradley_terry",
      label: "Bradley-Terry",
      description: "Todos a la vez",
    },
  ],
  startgg_event_slug: "tournament/cs/event/singles",
  event_date: "2026-11-14T03:00:00Z",
  window_start: "2025-11-14T03:00:00Z",
  data_cutoff: "2026-10-21T19:58:48Z",
  refresh: { status: "IDLE", started_at: null, progress: null, error: null },
  dataset: {
    entrants: 2,
    sets: 30,
    counted_sets: 20,
    events: 5,
    offline_events: 4,
    classifications: { played: 20, bye: 10 },
  },
  merges: [],
  duplicates: [],
  run: {
    id: "r",
    created_at: "2026-10-26T15:00:00Z",
    actor: "cli",
    algorithm_version: "v1",
    parameters: { conservative_k: 2, rating_weight: 0.5 },
    window_start: "2025-11-14T03:00:00Z",
    window_end: "2026-11-14T03:00:00Z",
    data_cutoff: "2026-10-21T19:58:48Z",
    set_count: 20,
    event_count: 5,
    offline_event_count: 4,
    player_count: 9,
  },
  seeds: [
    row(1, "Ace"),
    row(2, "Bee", {
      seed_algorithm: 1,
      override: {
        player_id: "2",
        seed: 2,
        reason: "Conocido local",
        actor: "Org",
        updated_at: null,
      },
    }),
  ],
};

describe("seeding board", () => {
  it("shows data window, explanations and manual adjustments", async () => {
    signIn();
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(JSON.stringify(view)))),
    );
    render(<SeedingBoard slug="cs" />);
    expect(
      await screen.findByRole("heading", { name: "Center Stage" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/\(método 1\)/)).toBeInTheDocument();
    // Sections are tabs (pages got too long): the data window lives in its own.
    expect(screen.getByRole("tab", { name: "Pools" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Datos e identidades" }));
    expect(
      screen.getByText(/14\/11\/2025 al 14\/11\/2026/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Seeds" }));
    expect(
      screen.getByRole("button", { name: "Exportar CSV" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Despublicar" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bee" }));
    expect(screen.getByText("Razón de Bee")).toBeInTheDocument();
    expect(screen.getByText(/Conocido local/)).toBeInTheDocument();
  });

  it("moves a player with the stored admin key", async () => {
    signIn();
    const calls: { url: string; init?: RequestInit }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push({ url, init });
        if (url.endsWith("/session"))
          return Promise.resolve(
            new Response(JSON.stringify({ actor: "Org" })),
          );
        if (init?.method === "PUT")
          return Promise.resolve(
            new Response(JSON.stringify({ status: "moved" })),
          );
        return Promise.resolve(new Response(JSON.stringify(view)));
      }),
    );
    render(<SeedingBoard slug="cs" />);
    await screen.findByRole("heading", { name: "Center Stage" });
    const down = await screen.findByRole("button", { name: "Bajar a Ace" });
    fireEvent.click(down);
    await waitFor(() =>
      expect(calls.some((c) => c.init?.method === "PUT")).toBe(true),
    );
    const put = calls.find((c) => c.init?.method === "PUT")!;
    expect(put.url).toContain("/seeding/cs/overrides/1");
    expect(JSON.parse(String(put.init?.body))).toMatchObject({ seed: 2 });
    expect((put.init?.headers as Record<string, string>).Authorization).toBe(
      "Bearer secret-key",
    );
  });

  it("previews another method and adopts it as official", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    sessionStorage.setItem(
      "seeding-admin",
      JSON.stringify({ key: "secret-key", name: "Org" }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return Promise.resolve(
          new Response(
            JSON.stringify(
              init?.method === "POST" ? { status: "recalculated" } : view,
            ),
          ),
        );
      }),
    );
    render(<SeedingBoard slug="cs" />);
    await screen.findByRole("heading", { name: "Center Stage" });
    fireEvent.change(screen.getByLabelText("Ver con el método"), {
      target: { value: "bradley_terry" },
    });
    expect(screen.getByText(/Vista previa/)).toBeInTheDocument();
    const names = screen
      .getAllByRole("button", { name: /^(Ace|Bee)$/ })
      .map((b) => b.textContent);
    expect(names).toEqual(["Bee", "Ace"]);
    // Manual moves are only offered on the official order.
    expect(screen.queryByRole("button", { name: /Bajar a/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Bee" }));
    expect(screen.getByText("BT de Bee")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Usar como método oficial" }),
    );
    await waitFor(() =>
      expect(calls.some((c) => c.init?.method === "POST")).toBe(true),
    );
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.url).toContain("/seeding/cs/recalculate");
    expect(JSON.parse(String(post.init?.body))).toEqual({
      method: "bradley_terry",
    });
  });

  it("asks to recalculate when the stored run predates a method", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    sessionStorage.setItem(
      "seeding-admin",
      JSON.stringify({ key: "secret-key", name: "Org" }),
    );
    const newer = {
      ...view,
      methods: [
        ...view.methods,
        { id: "weighted_bt", label: "BT ponderado", description: "Pesos" },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return Promise.resolve(
          new Response(
            JSON.stringify(
              init?.method === "POST" ? { status: "recalculated" } : newer,
            ),
          ),
        );
      }),
    );
    render(<SeedingBoard slug="cs" />);
    await screen.findByRole("heading", { name: "Center Stage" });
    fireEvent.change(screen.getByLabelText("Ver con el método"), {
      target: { value: "weighted_bt" },
    });
    expect(screen.getByText(/Sin datos para este método/)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Usar como método oficial" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Recalcular ahora" }));
    await waitFor(() =>
      expect(calls.some((c) => c.init?.method === "POST")).toBe(true),
    );
    const post = calls.find((c) => c.init?.method === "POST")!;
    // A plain recalculation: the official method stays.
    expect(JSON.parse(String(post.init?.body))).toEqual({});
  });

  it("shows rankings without manual moves and hides low-activity players", async () => {
    const ranking: SeedingView = {
      ...view,
      kind: "ranking",
      country_code: "PY",
      name: "Ranking Paraguay",
      run: { ...view.run!, parameters: { min_sets: 10 } },
      seeds: [
        row(1, "Ace"),
        row(2, "Bee"),
        row(3, "Cid", { eligible: false, flags: ["menos de 10 sets"] }),
      ],
    };
    sessionStorage.setItem(
      "seeding-admin",
      JSON.stringify({ key: "secret-key", name: "Org" }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(JSON.stringify(ranking)))),
    );
    render(<SeedingBoard slug="rk" base="rankings" />);
    await screen.findByRole("heading", { name: "Ranking Paraguay" });
    expect(
      screen.getByText(/Publicado: lo ve cualquier visitante/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cid" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Bajar a/ })).toBeNull();
    // Organizers download the share image and the month's ranking from their tab.
    expect(screen.queryByRole("tab", { name: "Pools" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Imágenes" }));
    expect(
      screen.getByRole("link", { name: "Descargar imagen para redes" }),
    ).toHaveAttribute("href", `/og/ranking/${ranking.slug}`);
    expect(
      screen.getByRole("link", { name: "Descargar ranking del mes" }),
    ).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/og\/ranking\/cs\/mes\?month=\d{4}-\d{2}$/),
    );
    expect(
      screen.getByRole("link", {
        name: "Descargar ranking del mes (horizontal)",
      }),
    ).toHaveAttribute(
      "href",
      expect.stringMatching(
        /^\/og\/ranking\/cs\/mes\?month=\d{4}-\d{2}&format=wide$/,
      ),
    );
    fireEvent.click(screen.getByRole("tab", { name: "Ranking" }));
    fireEvent.click(
      screen.getByRole("button", {
        name: /Mostrar 1 jugadores que no entran/,
      }),
    );
    expect(screen.getByRole("button", { name: "Cid" })).toBeInTheDocument();
  });

  it("previews a smaller margin for few data and applies it", async () => {
    // Ace: many sets (small RD). Bee: few sets, higher level, big RD.
    const ranking: SeedingView = {
      ...view,
      kind: "ranking",
      name: "Ranking Paraguay",
      method: "glicko2",
      methods: [{ id: "glicko2", label: "Glicko-2", description: "Glicko" }],
      run: { ...view.run!, parameters: { conservative_k: 2 } },
      seeds: [
        row(1, "Ace", {
          rating: 1971,
          rd: 62,
          scores: { glicko2: 1847 },
          ranks: { glicko2: 1 },
        }),
        row(2, "Bee", {
          rating: 1799,
          rd: 138,
          scores: { glicko2: 1523 },
          ranks: { glicko2: 2 },
        }),
        row(3, "Cid", {
          rating: 1700,
          rd: 60,
          scores: { glicko2: 1580 },
          ranks: { glicko2: 3 },
        }),
      ],
    };
    const calls: { url: string; init?: RequestInit }[] = [];
    signIn();
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return Promise.resolve(
          new Response(
            JSON.stringify(
              init?.method === "POST" ? { status: "recalculated" } : ranking,
            ),
          ),
        );
      }),
    );
    render(<SeedingBoard slug="rk" base="rankings" />);
    await screen.findByRole("heading", { name: "Ranking Paraguay" });
    const order = () =>
      screen
        .getAllByRole("button", { name: /^(Ace|Bee|Cid)$/ })
        .map((b) => b.textContent);
    expect(screen.queryByText(/Vista previa/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Margen por pocos datos"), {
      target: { value: "1" },
    });
    // 1971-62 = 1909, 1799-138 = 1661, 1700-60 = 1640: Bee passes Cid.
    expect(order()).toEqual(["Ace", "Bee", "Cid"]);
    expect(screen.getByText(/Vista previa/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Margen por pocos datos"), {
      target: { value: "3" },
    });
    // 1971-186 = 1785, 1799-414 = 1385, 1700-180 = 1520: Bee drops below Cid.
    expect(order()).toEqual(["Ace", "Cid", "Bee"]);
    expect(screen.getByText(/▼1 \(hoy 2\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Usar este margen" }));
    await waitFor(() =>
      expect(calls.some((c) => c.init?.method === "POST")).toBe(true),
    );
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.url).toContain("/seeding/rk/recalculate");
    expect(JSON.parse(String(post.init?.body))).toEqual({ conservative_k: 3 });
  });

  it("shows readers a clean published seeding without tools", async () => {
    const calls: RequestInit[] = [];
    const publicView: PublicSeedingView = {
      slug: "cs",
      name: "Center Stage",
      kind: "seeding",
      country_code: null,
      published: true,
      public: true,
      method: "combined",
      method_label: "Combinado",
      startgg_event_slug: null,
      event_date: "2026-11-14T03:00:00Z",
      window_start: "2025-11-14T03:00:00Z",
      data_cutoff: null,
      run: null,
      seeds: [
        {
          seed: 1,
          gamer_tag: "Ace",
          mains: [
            {
              character: "Ryu",
              icon: "https://images.start.gg/r.png",
              games: 9,
              share: 90,
            },
          ],
        },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push(init || {});
        return Promise.resolve(new Response(JSON.stringify(publicView)));
      }),
    );
    render(<SeedingBoard slug="cs" />);
    await screen.findByRole("heading", { name: "Center Stage" });
    expect(screen.getByRole("img", { name: "Ryu" })).toBeInTheDocument();
    for (const tool of [/Exportar/, /Publicar/, /Recalcular/, /Entrar/])
      expect(screen.queryByRole("button", { name: tool })).toBeNull();
    expect(screen.queryByText(/Datos analizados/)).toBeNull();
    expect(
      (calls[0].headers as Record<string, string>).Authorization,
    ).toBeUndefined();
  });

  it("keeps the legacy key in /admin during the transition", async () => {
    setMe({
      user: null,
      legacy_admin_key: true,
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify({ actor: "clave:Org" }))),
      ),
    );
    render(<AdminPanel />);
    expect(
      screen.getByRole("link", { name: "Ingresar con tu cuenta" }),
    ).toHaveAttribute("href", "/ingresar?next=%2Fadmin");
    fireEvent.change(screen.getByLabelText("Tu nombre"), {
      target: { value: "Org" },
    });
    fireEvent.change(screen.getByLabelText("Clave de administración"), {
      target: { value: "secret-key" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Entrar" }));
    expect(
      await screen.findByText(/Entraste con la clave compartida/),
    ).toBeInTheDocument();
    expect(JSON.parse(sessionStorage.getItem("seeding-admin")!)).toEqual({
      key: "secret-key",
      name: "Org",
    });
    fireEvent.click(screen.getByRole("button", { name: "Olvidar la clave" }));
    expect(
      await screen.findByLabelText("Clave de administración"),
    ).toBeInTheDocument();
  });

  it("hides the legacy key once the API stops accepting it", () => {
    render(<AdminPanel />);
    expect(screen.queryByLabelText("Clave de administración")).toBeNull();
    expect(
      screen.getByRole("link", { name: "Ingresar con tu cuenta" }),
    ).toBeInTheDocument();
  });

  it("opens the tools with an administrator's own session", () => {
    setMe({
      user: {
        id: "u1",
        username: "org",
        display_name: "Org",
        name: "Org",
        role: "admin",
        email: "org@example.com",
        player: null,
      },
      legacy_admin_key: false,
    });
    render(<AdminPanel />);
    expect(screen.getByText(/Sesión de/)).toHaveTextContent("@org");
    expect(screen.getByRole("link", { name: "Vinculaciones" })).toBeVisible();
    // Superadmin tools stay hidden for an administrator.
    expect(screen.queryByRole("link", { name: "Usuarios y roles" })).toBeNull();
  });

  it("tells a signed-in user without a role that they cannot enter", () => {
    setMe({
      user: {
        id: "u2",
        username: "ana",
        display_name: "Ana",
        name: "Ana",
        role: "user",
        email: "ana@example.com",
        player: null,
      },
      legacy_admin_key: false,
    });
    render(<AdminPanel />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "no tiene permisos de administración",
    );
  });
});
