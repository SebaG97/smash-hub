import { expect, it } from "vitest";
import { rankingMonths } from "../src/components/seeding-board";
import { highlights, monthlyLayout, type Monthly } from "../src/lib/og-monthly";

it("lists a ranking's months in Asunción time", () => {
  expect(rankingMonths("2025-11-14T03:00:00Z", "2026-02-10T12:00:00Z")).toEqual(
    ["2025-11", "2025-12", "2026-01", "2026-02"],
  );
  // 1 March 01:00 UTC is still 28 February in Asunción.
  expect(rankingMonths("2026-02-01T12:00:00Z", "2026-03-01T01:00:00Z")).toEqual(
    ["2026-02"],
  );
});

it("fits the whole ranking in the horizontal image", () => {
  expect(monthlyLayout(87)).toMatchObject({
    width: 1080,
    height: 1350,
    shown: 64,
    columns: 2,
    columnWidth: 488,
  });
  expect(monthlyLayout(87, "wide")).toMatchObject({
    width: 1920,
    height: 1080,
    shown: 87,
    columns: 4,
    perColumn: 22,
  });
  for (const players of [0, 1, 20, 60, 61, 87, 104, 200]) {
    const l = monthlyLayout(players, "wide");
    expect(l.columns * l.perColumn).toBeGreaterThanOrEqual(l.shown);
    expect(l.perColumn * l.rowHeight).toBeLessThanOrEqual(785);
    expect(l.rowHeight).toBeGreaterThanOrEqual(30);
  }
});

it("sums up the month under the table", () => {
  const base = { compared: true, left: 2 } as Monthly;
  const row = (tag: string, change: number | null, isNew = false) => ({
    place: 1,
    change,
    new: isNew,
    tag,
    wins: 1,
    losses: 0,
  });
  expect(
    highlights(base, [
      row("vBash", 7),
      row("Topo", 5),
      row("STONET", null, true),
    ]),
  ).toBe("Mayor subida: vBash (+7) · Entra: STONET · Salen 2 jugadores");
  expect(highlights({ ...base, compared: false }, [])).toBe(
    "Primer mes del ranking",
  );
});
