import React from "react";
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import {
  PlayerOfMonthCard,
  type PlayerOfMonth,
} from "../src/components/insights";
import { resultLines } from "../src/lib/og-player-of-month";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

const month = {
  month: "2026-10",
  label: "octubre de 2026",
  in_progress: false,
  months: ["2026-10"],
  regions: [
    {
      region: "cde",
      name: "Ciudad del Este",
      winner: {
        id: "m",
        tag: "MasterHand",
        points: 33,
        results: [
          {
            tournament: "SaN's 10 (2026)",
            tournament_id: "t",
            placement: 3,
            entrants: 16,
            seed: 10,
            upsets: 4,
            top10_wins: 0,
            points: 33,
          },
        ],
      },
      runners: [],
    },
    { region: "central", name: "Gran Asunción", winner: null, runners: [] },
  ],
} as unknown as PlayerOfMonth;

it("explains a result in words", () => {
  expect(
    resultLines({
      tournament: "SaN's 10 (2026)",
      placement: 3,
      entrants: 16,
      seed: 10,
      upsets: 4,
      wins: [
        { tag: "Nhorko", seed: 2 },
        { tag: "Sapphire", seed: 6 },
        { tag: "Cry", seed: 7 },
      ],
    }),
  ).toEqual({
    title: "3.º de 16 en SaN's 10 (2026)",
    overall: "",
    facts: "Era seed 10 · 4 sorpresas",
    beaten: "Le ganó a Nhorko (seed 2), Sapphire (seed 6) y Cry (seed 7)",
  });
  expect(
    resultLines({
      tournament: "Copa",
      placement: 1,
      entrants: null,
      seed: null,
      upsets: 1,
    }),
  ).toEqual({
    title: "1.º en Copa",
    overall: "",
    facts: "1 sorpresa",
    beaten: "",
  });
});

it("tells the place among locals from the one in the bracket", () => {
  const result = {
    tournament: "Center Stage 2026",
    placement: 1,
    entrants: 103,
    seed: 12,
    overall_placement: 5,
    overall_seed: 19,
    upsets: 3,
  };
  expect(resultLines(result)).toEqual({
    title: "1.º entre los locales en Center Stage 2026",
    overall: "5.º de 103 en general",
    facts: "Seed 12 entre los locales (19 en general) · 3 sorpresas",
    beaten: "",
  });
  // Guests can move only one of the two numbers.
  expect(resultLines({ ...result, overall_placement: 1 })).toMatchObject({
    title: "1.º de 103 en Center Stage 2026",
    overall: "",
    facts: "Seed 12 entre los locales (19 en general) · 3 sorpresas",
  });
  expect(resultLines({ ...result, overall_seed: 12 })).toMatchObject({
    overall: "5.º de 103 en general",
    facts: "Era seed 12 · 3 sorpresas",
  });
  expect(resultLines({ ...result, entrants: null }).overall).toBe(
    "5.º en general",
  );
});

it("offers the image to organizers only", () => {
  const { unmount } = render(<PlayerOfMonthCard p={month} />);
  expect(screen.queryByRole("link", { name: /Descargar imagen/ })).toBeNull();
  unmount();
  sessionStorage.setItem(
    "seeding-admin",
    JSON.stringify({ key: "secret-key", name: "Org" }),
  );
  render(<PlayerOfMonthCard p={month} />);
  expect(
    screen.getByRole("link", { name: "Descargar imagen del jugador del mes" }),
  ).toHaveAttribute("href", "/og/jugador-del-mes?month=2026-10");
});
