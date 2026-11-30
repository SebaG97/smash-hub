// @vitest-environment node
import sharp from "sharp";
import { afterEach, expect, it, vi } from "vitest";
import { isStartggImage, tournamentArt } from "../src/lib/og-tournament-art";

afterEach(() => vi.unstubAllGlobals());

const box = { width: 540, height: 100 };
let n = 0;
/** A new URL each time: results are kept in memory by URL. */
const url = () => `https://images.start.gg/images/${++n}.png`;

async function picture(width: number, height: number) {
  return sharp({
    create: { width, height, channels: 4, background: "#3366cc" },
  })
    .png()
    .toBuffer();
}

function serve(data: Buffer, status = 200) {
  const fetcher = vi.fn(() =>
    Promise.resolve(new Response(new Uint8Array(data), { status })),
  );
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

it("only downloads pictures from start.gg", async () => {
  expect(isStartggImage("https://images.start.gg/a.png")).toBe(true);
  for (const bad of [
    undefined,
    "",
    "nope",
    "http://images.start.gg/a.png",
    "https://images.start.gg.evil.com/a.png",
    "https://evilstart.gg/a.png",
    "https://127.0.0.1/a.png",
  ])
    expect(isStartggImage(bad)).toBe(false);
  const fetcher = serve(await picture(10, 10));
  expect(
    await tournamentArt(
      { images: { profile: "https://127.0.0.1/a.png" } },
      box,
      100,
    ),
  ).toEqual({ logo: null, background: null });
  expect(fetcher).not.toHaveBeenCalled();
});

it("fits the whole logo and fills the header, downloading each once", async () => {
  const fetcher = serve(await picture(800, 400));
  const images = { profile: url(), banner: url() };
  const art = await tournamentArt({ images }, box, 100);
  expect(art.logo).toMatchObject({ width: 100, height: 50 });
  expect(art.background).toMatchObject(box);
  expect(art.background!.src).toMatch(/^data:image\/jpeg;base64,/);
  await tournamentArt({ images }, box, 100);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("uses the logo's colors without a banner, even when the logo is hidden", async () => {
  serve(await picture(300, 300));
  const images = { profile: url() };
  const shown = await tournamentArt({ images }, box, 100);
  expect(shown.logo && shown.background).toBeTruthy();
  const hidden = await tournamentArt({ images, logo: false }, box, 100);
  expect(hidden.logo).toBeNull();
  expect(hidden.background).toBeTruthy();
});

it("goes on without pictures when there are none or they cannot be read", async () => {
  const none = { logo: null, background: null };
  expect(await tournamentArt(undefined, box, 100)).toEqual(none);
  expect(await tournamentArt({ images: null }, box, 100)).toEqual(none);
  const images = { profile: url(), banner: url() };
  serve(Buffer.from("not found"), 404);
  expect(await tournamentArt({ images }, box, 100)).toEqual(none);
  serve(Buffer.from("not an image"));
  expect(await tournamentArt({ images }, box, 100)).toEqual(none);
  // A failure is not kept: it works once start.gg answers again.
  serve(await picture(300, 300));
  expect((await tournamentArt({ images }, box, 100)).logo).toBeTruthy();
});
