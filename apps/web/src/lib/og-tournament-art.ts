import sharp from "sharp";

/**
 * A tournament's start.gg logo and banner for its results images. They are only
 * decoration: whatever cannot be read is left out and the image is made without it.
 */
export type TournamentBrand = {
  images?: { profile?: string; banner?: string } | null;
  /** False hides the logo (e.g. when it is the club's own); the background stays. */
  logo?: boolean;
};

export type Picture = { src: string; width: number; height: number };
type Box = { width: number; height: number };

const CONCRETE = "#26221f";
const MAX_BYTES = 20 * 1024 * 1024;
const TIMEOUT_MS = 8000;
const MAX_ENTRIES = 80;
// On a 1080 px wide image. A banner stays recognizable without its date and place being
// readable; a logo used as background only lends its colors, as it is already shown.
const BANNER_BLUR = 6;
const LOGO_BLUR = 34;

const cache = new Map<string, Promise<Picture | null>>();

/** Keeps the results in memory, but not the failures: the next request tries again. */
function remember(key: string, make: () => Promise<Picture>) {
  let entry = cache.get(key);
  if (!entry) {
    entry = make().catch(() => null);
    entry.then((r) => r ?? cache.delete(key));
    if (cache.size >= MAX_ENTRIES) cache.delete(cache.keys().next().value!);
    cache.set(key, entry);
  }
  return entry;
}

/** The server only downloads pictures from start.gg. */
export function isStartggImage(url: string | undefined): url is string {
  if (!url) return false;
  try {
    const { protocol, hostname } = new URL(url);
    return protocol === "https:" && hostname.endsWith(".start.gg");
  } catch {
    return false;
  }
}

async function download(url: string) {
  const r = await fetch(url, {
    signal: AbortSignal.timeout(TIMEOUT_MS),
    redirect: "error",
  });
  if (!r.ok || Number(r.headers.get("content-length") ?? 0) > MAX_BYTES)
    throw new Error("image");
  const data = Buffer.from(await r.arrayBuffer());
  if (data.length > MAX_BYTES) throw new Error("size");
  return sharp(data, { limitInputPixels: 50_000_000 });
}

/** The whole logo, never cropped, at twice its size on the image. */
async function makeLogo(url: string, size: number): Promise<Picture> {
  const { data, info } = await (
    await download(url)
  )
    .resize({ width: size * 2, height: size * 2, fit: "inside" })
    .png()
    .toBuffer({ resolveWithObject: true });
  return {
    src: `data:image/png;base64,${data.toString("base64")}`,
    width: Math.round(info.width / 2),
    height: Math.round(info.height / 2),
  };
}

/** Darker on the left, where the title is, and fading into the image at the bottom. */
function shade({ width, height }: Box) {
  return Buffer.from(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">
<defs>
<linearGradient id="x"><stop offset="0" stop-color="${CONCRETE}" stop-opacity=".82"/><stop offset=".55" stop-color="${CONCRETE}" stop-opacity=".7"/><stop offset="1" stop-color="${CONCRETE}" stop-opacity=".35"/></linearGradient>
<linearGradient id="y" x2="0" y2="1"><stop offset=".72" stop-color="${CONCRETE}" stop-opacity="0"/><stop offset="1" stop-color="${CONCRETE}"/></linearGradient>
</defs>
<rect width="100%" height="100%" fill="url(#x)"/><rect width="100%" height="100%" fill="url(#y)"/>
</svg>`,
  );
}

async function makeBackground(
  url: string,
  box: Box,
  blur: number,
): Promise<Picture> {
  const data = await (
    await download(url)
  )
    .flatten({ background: CONCRETE })
    .resize({ ...box, fit: "cover" })
    .blur((blur * box.width) / 1080)
    .composite([{ input: shade(box) }])
    .jpeg({ quality: 90 })
    .toBuffer();
  return { src: `data:image/jpeg;base64,${data.toString("base64")}`, ...box };
}

/** The logo (up to `size` px) and the header background, each null when unavailable. */
export async function tournamentArt(
  brand: TournamentBrand | undefined,
  box: Box,
  size: number,
): Promise<{ logo: Picture | null; background: Picture | null }> {
  const [profile, banner] = [brand?.images?.profile, brand?.images?.banner].map(
    (url) => (isStartggImage(url) ? url : null),
  );
  const background = (url: string, blur: number) =>
    remember(`bg/${box.width}x${box.height}/${blur}/${url}`, () =>
      makeBackground(url, box, blur),
    );
  const [logo, fromBanner] = await Promise.all([
    profile && brand?.logo !== false
      ? remember(`logo/${size}/${profile}`, () => makeLogo(profile, size))
      : null,
    banner ? background(banner, BANNER_BLUR) : null,
  ]);
  return {
    logo,
    background:
      fromBanner ?? (profile ? await background(profile, LOGO_BLUR) : null),
  };
}
