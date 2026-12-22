// brand-ios-golden.spec.ts
//
// Keeps the iOS app's committed branding in step with Brand_Config. The app
// builds in Xcode alone, so generate-ios-assets.ts writes its outputs into
// ios/ and they are committed. This spec fails when they no longer match what
// the generator would write for the current brand.config.ts (a colour, the
// app's name, or a logo/icon source changed without the generator running),
// and says how to fix it.
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fromProjectRoot } from '../testing/project-root';
import {
  IOS_REFERENCE_BACKGROUNDS,
  ICON_FILES,
  LOGO_FILES,
  accentColorsetJson,
  accentFillColorsetJson,
  appIconsetJson,
  brandingXcconfig,
  imageSourcesHash,
  iosPaths,
  logoImagesetJson,
  resolveIosBranding,
} from '../../scripts/branding/generate-ios-assets';
import { CONTRAST_TARGET_AA, contrastRatio, hexToSrgb } from '../../scripts/branding/color-math';
import { normalizeNativeAppName } from './brand-config.normalize';
import { DEFAULT_NATIVE_APP_NAME } from './brand.defaults';
import { BRAND_CONFIG } from './brand.config';
import { BRAND_CONFIG as EXAMPLE_CUSTOM_BRAND_CONFIG } from './example-custom-brand.config';
import type { BrandConfigError } from './brand.types';

const paths = iosPaths(fromProjectRoot());
const REGENERATE = 'Run `npm run prebuild` in frontend/ai.client and commit the changes under ios/.';

/** A committed text file, with CRLF folded (a Windows checkout). */
const committed = (path: string): string => readFileSync(path, 'utf8').replace(/\r\n/g, '\n');

const toUnit = (bytes: [number, number, number]): [number, number, number] =>
  bytes.map((b) => b / 255) as [number, number, number];

describe.skipIf(!existsSync(paths.assets))('iOS branding (ios/) matches Brand_Config', () => {
  const branding = resolveIosBranding(BRAND_CONFIG, paths);

  it('AccentColor is colors.primary, made legible on iOS backgrounds', () => {
    expect(committed(paths.accentColor), REGENERATE).toBe(accentColorsetJson(branding.accent));
    expect(committed(paths.accentFill), REGENERATE).toBe(accentFillColorsetJson(branding.accent));
  });

  it('Logo and AppIcon sets are the generated ones', () => {
    expect(committed(resolve(paths.logoDir, 'Contents.json')), REGENERATE).toBe(logoImagesetJson());
    expect(committed(resolve(paths.appIconDir, 'Contents.json')), REGENERATE).toBe(appIconsetJson());
    for (const file of Object.values(LOGO_FILES)) {
      expect(existsSync(resolve(paths.logoDir, file)), `${file} missing. ${REGENERATE}`).toBe(true);
    }
    for (const file of Object.values(ICON_FILES)) {
      expect(existsSync(resolve(paths.appIconDir, file)), `${file} missing. ${REGENERATE}`).toBe(true);
    }
  });

  it('Branding.xcconfig carries nativeAppName and the hash of the current logo and icon sources', () => {
    expect(committed(paths.brandingXcconfig), REGENERATE).toBe(
      brandingXcconfig(branding.displayName, imageSourcesHash(branding, paths)),
    );
  });

  it('records no colour or name errors for the shipped config', () => {
    expect(branding.errors.filter((e) => e.field === 'colors.primary' || e.field === 'nativeAppName')).toEqual([]);
  });
});

describe('iOS accent contrast', () => {
  const configs = {
    default: BRAND_CONFIG,
    example: EXAMPLE_CUSTOM_BRAND_CONFIG,
    'a pale brand': { ...BRAND_CONFIG, colors: { ...BRAND_CONFIG.colors, primary: '#93FA58' } },
    'a dark brand': { ...BRAND_CONFIG, colors: { ...BRAND_CONFIG.colors, primary: '#1a1a40' } },
  };

  it.each(Object.entries(configs))('%s: AA on systemGroupedBackground and dark secondarySystemBackground', (_, config) => {
    const { accent } = resolveIosBranding(config, paths);
    expect(contrastRatio(toUnit(accent.light), hexToSrgb(IOS_REFERENCE_BACKGROUNDS.light))).toBeGreaterThanOrEqual(
      CONTRAST_TARGET_AA,
    );
    expect(contrastRatio(toUnit(accent.dark), hexToSrgb(IOS_REFERENCE_BACKGROUNDS.dark))).toBeGreaterThanOrEqual(
      CONTRAST_TARGET_AA,
    );
  });

  it.each(Object.entries(configs))('%s: white text on AccentFill clears AA', (_, config) => {
    const { accent } = resolveIosBranding(config, paths);
    expect(contrastRatio([1, 1, 1], toUnit(accent.fill))).toBeGreaterThanOrEqual(CONTRAST_TARGET_AA);
  });

  it('keeps a brand colour that already passes exactly', () => {
    const { accent } = resolveIosBranding({ ...BRAND_CONFIG, colors: { ...BRAND_CONFIG.colors, primary: '#0033a0' } }, paths);
    expect(accent.light).toEqual([0x00, 0x33, 0xa0]);
  });

  it('falls back to the default primary for an invalid hex, with an error', () => {
    const { accent, errors } = resolveIosBranding(
      { ...BRAND_CONFIG, colors: { ...BRAND_CONFIG.colors, primary: 'blue' } },
      paths,
    );
    expect(accent.light).toEqual([0x00, 0x33, 0xa0]);
    expect(errors.map((e) => e.field)).toContain('colors.primary');
  });
});

describe('nativeAppName', () => {
  it.each(['AgentCore', 'Expo AI', 'Café IA', "O'Hare AI", 'R&D+', 'A', 'x'.repeat(30)])('accepts %j', (name) => {
    const errors: BrandConfigError[] = [];
    expect(normalizeNativeAppName(name, errors)).toBe(name);
    expect(errors).toEqual([]);
  });

  it.each([
    ['empty', ''],
    ['a leading space', ' AgentCore'],
    ['a trailing space', 'AgentCore '],
    ['an xcconfig comment', 'Agent//Core'],
    ['a build-setting reference', '$(PRODUCT_NAME)'],
    ['a newline', 'Agent\nCore'],
    ['over 30 characters', 'x'.repeat(31)],
    ['not a string', 42],
  ])('rejects %s', (_, value) => {
    const errors: BrandConfigError[] = [];
    expect(normalizeNativeAppName(value, errors)).toBe(DEFAULT_NATIVE_APP_NAME);
    expect(errors.map((e) => e.field)).toEqual(['nativeAppName']);
  });

  it('uses the default without an error when it is left out', () => {
    const errors: BrandConfigError[] = [];
    expect(normalizeNativeAppName(undefined, errors)).toBe(DEFAULT_NATIVE_APP_NAME);
    expect(errors).toEqual([]);
  });
});
