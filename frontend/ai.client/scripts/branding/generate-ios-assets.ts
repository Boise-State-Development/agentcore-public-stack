/**
 * iOS_Asset_Generator (build-time).
 *
 * Brands the iOS app (`ios/` at the repo root) from the same Brand_Config the
 * web app reads, so a fork rebrands both by editing one file:
 *
 *   colors.primary        -> ios/AgentCore/Assets.xcassets/AccentColor.colorset
 *                            (the app's tint, light and dark), and
 *                            AccentFill.colorset (filled buttons with white
 *                            labels, the same in both appearances)
 *   logo.light/logo.dark  -> ios/AgentCore/Assets.xcassets/Logo.imageset
 *   public/favicon-source.png
 *                         -> ios/AgentCore/Assets.xcassets/AppIcon.appiconset
 *                            (plus dark and tinted icons drawn from logo.dark)
 *   nativeAppName         -> ios/Config/Branding.xcconfig
 *                            (CFBundleDisplayName, the name under the icon)
 *
 * The outputs are committed, because a fresh clone of the app must build in
 * Xcode alone, without Node. `brand-ios-golden.spec.ts` fails when they no
 * longer match Brand_Config, so a fork that edits a colour and forgets to run
 * the generator finds out in CI.
 *
 * What it deliberately does not carry over, so the app stays an iOS app:
 * fonts (SF Pro and Dynamic Type), the surface ramp (iOS system backgrounds
 * and materials), the numbered colour scales, and status colours (Apple's
 * system red/orange/green; see ios/AgentCore/Theme.swift).
 *
 * The accent is checked against iOS's own backgrounds rather than the web's
 * surfaces: AA (4.5:1) against systemGroupedBackground in light mode and
 * secondarySystemBackground in dark mode, moving lightness only, as
 * generate-brand-theme.ts does for `{role}-accessible(-dark)`.
 *
 * One colour can't be both: a dark-mode tint light enough to read as text on
 * a dark background is too light to carry white text (no shade of a brand
 * colour passes both). So filled controls get their own colour, AccentFill:
 * the light-mode accent in both appearances, which clears AA under white text
 * (it already clears it against systemGroupedBackground, which is darker than
 * white). That is the web's rule too: `bg-primary-accessible` has no `dark:`
 * override.
 *
 * Images: PNG logos are copied byte for byte. The icons are drawn with sharp,
 * whose output can differ between versions, so they are redrawn only when
 * their sources change: the sources' hash is kept in Branding.xcconfig.
 * Runs from `prestart` / `prebuild`; skips with a note when there is no
 * `ios/` beside the frontend (a checkout without the app).
 */

import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, extname, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

import type { BrandConfig, BrandConfigError } from '../../src/branding/brand.types';
import { DEFAULT_COLORS } from '../../src/branding/brand.defaults';
import { BRAND_CONFIG } from '../../src/branding/brand.config';
import {
  normalizeLogo,
  normalizeNativeAppName,
  resolveSurfaces,
} from '../../src/branding/brand-config.normalize';
import {
  HEX_COLOR_REGEX,
  findAccessibleLightnessDelta,
  hexToOklch,
  hexToSrgb,
  normalizeHex,
  oklchToSrgb,
} from './color-math';

/**
 * Bump when the drawing below changes, so the icons are redrawn even though
 * their sources didn't change.
 */
export const IOS_ASSET_GENERATOR_VERSION = 1;

/**
 * The iOS backgrounds the accent must read on. Light: systemGroupedBackground,
 * the darkest light background the app uses (lists and forms). Dark:
 * secondarySystemBackground, lighter than the black page and the binding
 * constraint for cards and grouped rows.
 */
export const IOS_REFERENCE_BACKGROUNDS = Object.freeze({
  light: '#f2f2f7',
  dark: '#1c1c1e',
});

/** App icon edge length; Xcode makes every other size from it. */
const ICON_SIZE = 1024;
/** The logo's share of the icon's width on the dark and tinted icons. */
const ICON_LOGO_SHARE = 0.62;

/**
 * Every path the generator reads or writes, from the frontend's root
 * (frontend/ai.client). A parameter rather than this file's own location,
 * because a spec runs from a bundled copy (src/testing/project-root.ts).
 */
export function iosPaths(frontendRoot: string) {
  const iosRoot = resolve(frontendRoot, '../../ios');
  const assets = resolve(iosRoot, 'AgentCore/Assets.xcassets');
  return {
    frontendRoot,
    publicDir: resolve(frontendRoot, 'public'),
    faviconSource: resolve(frontendRoot, 'public/favicon-source.png'),
    assets,
    accentColor: resolve(assets, 'AccentColor.colorset/Contents.json'),
    accentFill: resolve(assets, 'AccentFill.colorset/Contents.json'),
    logoDir: resolve(assets, 'Logo.imageset'),
    appIconDir: resolve(assets, 'AppIcon.appiconset'),
    brandingXcconfig: resolve(iosRoot, 'Config/Branding.xcconfig'),
  };
}

export type IosPaths = ReturnType<typeof iosPaths>;

type Srgb = [number, number, number];

/** The app's tint in both appearances, as sRGB bytes. */
export interface IosAccent {
  light: Srgb;
  dark: Srgb;
  /** Behind white text (filled buttons), in both appearances. */
  fill: Srgb;
}

/** Brand_Config resolved to everything the iOS app takes from it. */
export interface IosBranding {
  accent: IosAccent;
  displayName: string;
  /** surfaces.raised: behind a favicon source that has no opaque edge. */
  iconFallbackBackground: string;
  /** Logo files, absolute, as Brand_Config names them under public/. */
  logo: { light: string; dark: string };
  errors: BrandConfigError[];
}

const toBytes = (srgb: Srgb): Srgb => srgb.map((c) => Math.round(c * 255)) as Srgb;

/**
 * `hex` moved in OKLCH lightness only, just far enough to reach AA against
 * `background`. A colour that already passes is returned exactly, without a
 * round trip through OKLCH.
 */
function accessibleOn(hex: string, background: string, direction: 'darken' | 'lighten'): Srgb {
  const delta = findAccessibleLightnessDelta(hex, hexToSrgb(background), direction);
  if (delta === 0) {
    return toBytes(hexToSrgb(hex));
  }
  const { l, c, h } = hexToOklch(hex);
  return toBytes(oklchToSrgb(l + delta, c, h));
}

/** Pure: Brand_Config -> what the iOS app takes from it. */
export function resolveIosBranding(config: BrandConfig, paths: IosPaths): IosBranding {
  const errors: BrandConfigError[] = [];

  let primary = normalizeHex(DEFAULT_COLORS.primary);
  if (HEX_COLOR_REGEX.test(config.colors?.primary ?? '')) {
    primary = normalizeHex(config.colors.primary);
  } else {
    errors.push({
      field: 'colors.primary',
      value: config.colors?.primary,
      reason: 'colors.primary must be a 6-digit hex; the default primary is used for the iOS accent',
    });
  }
  // The iOS accent is measured against iOS's backgrounds, not these; only
  // `raised` is used, behind an icon (drawLightIcon).
  const surfaces = resolveSurfaces(config.surfaces, errors);

  const logo = normalizeLogo(config.logo, errors);
  const light = accessibleOn(primary, IOS_REFERENCE_BACKGROUNDS.light, 'darken');
  return {
    accent: {
      light,
      dark: accessibleOn(primary, IOS_REFERENCE_BACKGROUNDS.dark, 'lighten'),
      fill: light,
    },
    displayName: normalizeNativeAppName(config.nativeAppName, errors),
    iconFallbackBackground: normalizeHex(surfaces.raised),
    logo: { light: resolve(paths.publicDir, logo.light), dark: resolve(paths.publicDir, logo.dark) },
    errors,
  };
}

/** JSON as Xcode writes it into an asset catalog (`"key" : value`). */
function xcodeJson(value: unknown): string {
  return `${JSON.stringify(value, null, 2).replace(/^(\s*"[^"]*"):/gm, '$1 :')}\n`;
}

const XCODE_INFO = { author: 'xcode', version: 1 };
const DARK = [{ appearance: 'luminosity', value: 'dark' }];
const TINTED = [{ appearance: 'luminosity', value: 'tinted' }];

/** One sRGB colour as an asset catalog writes it. */
const colorJson = ([r, g, b]: Srgb) => ({
  'color-space': 'srgb',
  components: {
    alpha: '1.000',
    blue: `0x${b.toString(16).padStart(2, '0').toUpperCase()}`,
    green: `0x${g.toString(16).padStart(2, '0').toUpperCase()}`,
    red: `0x${r.toString(16).padStart(2, '0').toUpperCase()}`,
  },
});

/** AccentFill.colorset/Contents.json: one colour for both appearances. */
export function accentFillColorsetJson(accent: IosAccent): string {
  return xcodeJson({ colors: [{ color: colorJson(accent.fill), idiom: 'universal' }], info: XCODE_INFO });
}

/** AccentColor.colorset/Contents.json for the resolved accent. */
export function accentColorsetJson(accent: IosAccent): string {
  return xcodeJson({
    colors: [
      { color: colorJson(accent.light), idiom: 'universal' },
      { appearances: DARK, color: colorJson(accent.dark), idiom: 'universal' },
    ],
    info: XCODE_INFO,
  });
}

export const LOGO_FILES = Object.freeze({ light: 'Logo-Light.png', dark: 'Logo-Dark.png' });

/** Logo.imageset/Contents.json: one image per appearance, scaled by the view. */
export function logoImagesetJson(): string {
  return xcodeJson({
    images: [
      { filename: LOGO_FILES.light, idiom: 'universal' },
      { appearances: DARK, filename: LOGO_FILES.dark, idiom: 'universal' },
    ],
    info: XCODE_INFO,
  });
}

export const ICON_FILES = Object.freeze({
  any: 'AppIcon.png',
  dark: 'AppIcon-Dark.png',
  tinted: 'AppIcon-Tinted.png',
});

/** AppIcon.appiconset/Contents.json: the single-size icon with iOS 18's variants. */
export function appIconsetJson(): string {
  const icon = (filename: string, appearances?: typeof DARK) => ({
    ...(appearances ? { appearances } : {}),
    filename,
    idiom: 'universal',
    platform: 'ios',
    size: `${ICON_SIZE}x${ICON_SIZE}`,
  });
  return xcodeJson({
    images: [icon(ICON_FILES.any), icon(ICON_FILES.dark, DARK), icon(ICON_FILES.tinted, TINTED)],
    info: XCODE_INFO,
  });
}

/**
 * Hash of everything the images are made from: the generator's version, the
 * icon's fallback background, and the source files' paths and bytes (a
 * missing file counts as "missing").
 */
export function imageSourcesHash(
  branding: Pick<IosBranding, 'logo' | 'iconFallbackBackground'>,
  paths: IosPaths,
): string {
  const hash = createHash('sha256');
  hash.update(`v${IOS_ASSET_GENERATOR_VERSION}\n${branding.iconFallbackBackground}\n`);
  for (const path of [paths.faviconSource, branding.logo.light, branding.logo.dark]) {
    // Relative, so the hash is the same in every checkout.
    hash.update(`${relative(paths.frontendRoot, path).split(sep).join('/')}\n`);
    hash.update(readIfPresent(path) ?? Buffer.from('missing'));
  }
  return hash.digest('hex');
}

const HASH_LINE_PREFIX = '// branding-image-sources-sha256: ';

/** Config/Branding.xcconfig. */
export function brandingXcconfig(displayName: string, sourcesHash: string): string {
  return `// Generated by frontend/ai.client/scripts/branding/generate-ios-assets.ts. Do not edit by hand.
//
// Edit nativeAppName in frontend/ai.client/src/branding/brand.config.ts, then run
// \`npm run prebuild\` (or \`npm start\`) in frontend/ai.client. Included by
// Base.xcconfig. The hash below is what the app's logo and icons were drawn
// from, so they are redrawn only when their sources change.
${HASH_LINE_PREFIX}${sourcesHash}

AGENTCORE_DISPLAY_NAME = ${displayName}
`;
}

/** The sources hash recorded in a Branding.xcconfig, if any. */
export function recordedSourcesHash(xcconfig: string): string | undefined {
  const line = xcconfig.split(/\r?\n/).find((l) => l.startsWith(HASH_LINE_PREFIX));
  return line?.slice(HASH_LINE_PREFIX.length).trim();
}

/** A file's bytes, or undefined when it doesn't exist. One read, no separate existence check. */
function readIfPresent(path: string): Buffer | undefined {
  try {
    return readFileSync(path);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined;
    throw error;
  }
}

/** Write `contents` only when it differs, so an unchanged brand leaves git clean. */
function writeIfChanged(path: string, contents: string | Buffer): void {
  if (readIfPresent(path)?.equals(Buffer.from(contents))) {
    return;
  }
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, contents);
  console.log(`✏️  ${path}`);
}

/** A logo as PNG: copied when it already is one, converted otherwise. */
async function logoPng(path: string): Promise<Buffer> {
  const bytes = readFileSync(path);
  const { default: sharp } = await import('sharp');
  return extname(path).toLowerCase() === '.png' ? bytes : sharp(bytes).png().toBuffer();
}

/**
 * The light icon: the favicon source, full bleed and opaque, as iOS requires.
 * A source drawn as a rounded square (as the web's favicon usually is) has
 * transparent corners; they are filled with the colour at the middle of its
 * top edge, so iOS's own mask shows one shape and not a square behind a
 * rounded one. A source with no opaque edge (a bare glyph) sits on
 * surfaces.raised.
 */
async function drawLightIcon(source: Buffer, fallbackHex: string): Promise<Buffer> {
  const { default: sharp } = await import('sharp');
  const { data, info } = await sharp(source).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  // Down the middle column, past any transparent margin, to the first opaque
  // pixel within the top 8%.
  const [fr, fg, fb] = toBytes(hexToSrgb(normalizeHex(fallbackHex)));
  let background = { r: fr, g: fg, b: fb };
  for (let y = 0; y < Math.ceil(info.height * 0.08); y += 1) {
    const at = (y * info.width + Math.floor(info.width / 2)) * info.channels;
    if (data[at + 3] === 255) {
      background = { r: data[at], g: data[at + 1], b: data[at + 2] };
      break;
    }
  }
  return sharp(source)
    .resize(ICON_SIZE, ICON_SIZE, { fit: 'contain', background: { ...background, alpha: 1 } })
    .flatten({ background })
    .removeAlpha()
    .png()
    .toBuffer();
}

/**
 * The dark icon: the dark-theme logo centred on transparency, which iOS 18
 * puts on its own dark background. The tinted icon is the same in grey on
 * black, which iOS tints with the user's chosen colour.
 */
async function drawLogoIcon(logo: Buffer, tinted: boolean): Promise<Buffer> {
  // Loaded here, not at the top, so a spec can import the pure functions
  // above without the native module.
  const { default: sharp } = await import('sharp');
  const side = Math.round(ICON_SIZE * ICON_LOGO_SHARE);
  let glyph = sharp(logo).resize(side, side, { fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 } });
  if (tinted) {
    glyph = glyph.grayscale();
  }
  const canvas = sharp({
    create: {
      width: ICON_SIZE,
      height: ICON_SIZE,
      channels: 4,
      background: tinted ? { r: 0, g: 0, b: 0, alpha: 1 } : { r: 0, g: 0, b: 0, alpha: 0 },
    },
  }).composite([{ input: await glyph.png().toBuffer(), gravity: 'centre' }]);
  return tinted ? canvas.flatten({ background: '#000000' }).removeAlpha().png().toBuffer() : canvas.png().toBuffer();
}

/** Run the generator against BRAND_CONFIG and write into ios/. */
async function run(): Promise<void> {
  const paths = iosPaths(resolve(dirname(fileURLToPath(import.meta.url)), '../..'));
  if (!existsSync(paths.assets)) {
    console.log(`ℹ️  ${paths.assets} not found; iOS branding skipped.`);
    return;
  }

  const branding = resolveIosBranding(BRAND_CONFIG, paths);
  for (const error of branding.errors) {
    console.warn(
      `[generate-ios-assets] ${error.field}: ${error.reason}${error.value !== undefined ? ` (value: "${error.value}")` : ''}`,
    );
  }
  if (branding.displayName.length > 12) {
    console.warn(
      `[generate-ios-assets] nativeAppName "${branding.displayName}" is over 12 characters; iOS shortens it on the home screen.`,
    );
  }

  writeIfChanged(paths.accentColor, accentColorsetJson(branding.accent));
  writeIfChanged(paths.accentFill, accentFillColorsetJson(branding.accent));
  writeIfChanged(resolve(paths.logoDir, 'Contents.json'), logoImagesetJson());
  writeIfChanged(resolve(paths.appIconDir, 'Contents.json'), appIconsetJson());

  const sourcesHash = imageSourcesHash(branding, paths);
  const recorded = readIfPresent(paths.brandingXcconfig);
  const previous = recorded ? recordedSourcesHash(recorded.toString('utf8')) : undefined;

  if (previous !== sourcesHash) {
    const missing = [paths.faviconSource, branding.logo.light, branding.logo.dark].filter((p) => !existsSync(p));
    if (missing.length > 0) {
      // Keep whatever images ios/ has, and don't record a hash, so the next
      // run with the files in place draws them.
      for (const path of missing) {
        console.warn(`⚠️  [generate-ios-assets] ${path} not found; the app's logo and icons were left as they are.`);
      }
      writeIfChanged(paths.brandingXcconfig, brandingXcconfig(branding.displayName, previous ?? 'none'));
      return;
    }

    const [lightLogo, darkLogo] = await Promise.all([logoPng(branding.logo.light), logoPng(branding.logo.dark)]);
    writeIfChanged(resolve(paths.logoDir, LOGO_FILES.light), lightLogo);
    writeIfChanged(resolve(paths.logoDir, LOGO_FILES.dark), darkLogo);
    writeIfChanged(
      resolve(paths.appIconDir, ICON_FILES.any),
      await drawLightIcon(readFileSync(paths.faviconSource), branding.iconFallbackBackground),
    );
    writeIfChanged(resolve(paths.appIconDir, ICON_FILES.dark), await drawLogoIcon(darkLogo, false));
    writeIfChanged(resolve(paths.appIconDir, ICON_FILES.tinted), await drawLogoIcon(darkLogo, true));
  }

  writeIfChanged(paths.brandingXcconfig, brandingXcconfig(branding.displayName, sourcesHash));
}

// Runtime guard: only write files when run directly, not when imported by a spec.
const isMainModule = (() => {
  try {
    return resolve(process.argv[1] ?? '') === fileURLToPath(import.meta.url);
  } catch {
    return false;
  }
})();

if (isMainModule) {
  run().catch((error: unknown) => {
    console.error(`❌ iOS branding failed: ${error instanceof Error ? error.message : String(error)}`);
    process.exit(1);
  });
}
