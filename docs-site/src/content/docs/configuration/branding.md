---
title: Branding
description: Put your organization's name, logo, colors and app icon on the web app and the iOS app, from one config file.
sidebar:
  order: 8
---

A fork rebrands the web app and the iOS companion app in one place. Replace two
logo images and a favicon, edit
`frontend/ai.client/src/branding/brand.config.ts`, and run the build. Nothing
else in the code needs to change. Branding is fixed when the app is built: it is
not a setting in the admin console.

The repository ships with Boise State's branding as its default, on both apps.
Every value below replaces it.

## What to change

| File | What it is |
|---|---|
| `frontend/ai.client/public/img/logo-light.png` | Logo for light mode: the web app's side menu and new-chat greeting, and the iOS app's sign-in screen and new conversation |
| `frontend/ai.client/public/img/logo-dark.png` | The same, for dark mode. The iOS app's dark and tinted icons are drawn from it too |
| `frontend/ai.client/public/favicon-source.png` | Square source for the web favicons and the iOS app icon. Give it at least 1024×1024 |
| `frontend/ai.client/src/branding/brand.config.ts` | Every other value: see below |

Keep the logo file names, or point `logo` in `brand.config.ts` at your own.

In `brand.config.ts`:

| Field | Web app | iOS app |
|---|---|---|
| `colors.primary` | Buttons, links, focus rings, selected states | The app's tint, and the fill behind white button labels |
| `colors.secondary`, `colors.tertiary` | Secondary accents | Not used |
| `surfaces.light`, `surfaces.dark`, `surfaces.raised` | Page, card and dialog backgrounds, kept close to neutral | Not used: the app keeps iOS's own backgrounds |
| `appName` | The logo's alt text, and the installed web app's name | Not used |
| `pageTitle` | The browser tab's title | Not used |
| `greetingTemplates`, `fallbackGreetings`, `timeOfDayGreetings` | The new-chat greeting | Not used |
| `nativeAppName` | Not used | The name under the app's icon on the home screen |

Each color is a single 6-digit hex. The build works out the lighter and darker
shades from it, and moves a shade's lightness just far enough to keep text
readable (WCAG AA, 4.5:1). A value that isn't valid falls back to the default
and is named in the build output, so check there if a change doesn't show up.

The full guide, with the rules for each field, greeting behavior and how the
color shades are worked out, is
[`frontend/ai.client/src/branding/README.md`](https://github.com/Boise-State-Development/agentcore-public-stack/blob/main/frontend/ai.client/src/branding/README.md).

## Apply it

From `frontend/ai.client`:

```bash
npm run prebuild
```

`npm start` and `npm run build` run the same step for you, so the web app always
builds with your branding.

**Then commit what changed under `ios/` as well.** The iOS app has to build in
Xcode with nothing else installed, so its branding is written into the
repository rather than generated during the Xcode build. The step writes:

- `ios/AgentCore/Assets.xcassets/AccentColor` and `AccentFill`, from `colors.primary`
- `ios/AgentCore/Assets.xcassets/Logo`, from the two logo files
- `ios/AgentCore/Assets.xcassets/AppIcon`, from `favicon-source.png`, with iOS's dark and tinted icons
- `ios/Config/Branding.xcconfig`, holding `nativeAppName`

If `brand.config.ts` changes and those files aren't regenerated, the frontend
test `brand-ios-golden.spec.ts` fails in CI and says to run `npm run prebuild`.
Running the step again with nothing changed leaves the repository untouched.

## The iOS app

The app takes the brand's color, logo, icon and name, and leaves the rest to
iOS so it still behaves like an iOS app:

- **Color.** `colors.primary` becomes the app's tint for buttons, links,
  toggles, selection and the tab bar. It is checked against iOS's own
  backgrounds, and in dark mode it is usually lightened so it reads on black,
  as Apple's own blue is. Buttons filled with the brand color keep the
  light-mode shade in both modes, so their white labels stay readable. No
  single shade can do both.
- **Not carried over:** the web font (the app uses Apple's system font and
  Dynamic Type), surfaces (backgrounds, bars and sheets are iOS's own), and
  status colors. Errors stay red and waiting items orange whatever your brand
  color is, as on the web.
- **App icon.** iOS rounds the corners itself. If your favicon source is drawn
  as a rounded square with transparent corners, they are filled with the color
  at the middle of its top edge, so the icon keeps one shape. A source smaller
  than 1024×1024 is scaled up and may look soft.
- **`nativeAppName`** is 1–30 letters, digits, spaces and `. ' & + -`, and
  can't start or end with a space. Keep it to about 12 characters: iOS shortens
  longer names on the home screen, and the build warns about it. It defaults to
  `AgentCore`.

Your bundle id, signing team and Apple account are not branding. They go in the
untracked `ios/Config/Local.xcconfig`: see
[Push notifications](/agentcore-public-stack/configuration/push-notifications/#2-the-ios-apps-own-build-settings).
