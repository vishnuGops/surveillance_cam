# EYEz design rules

EYEz uses the design system of [vishnugops.com](https://vishnugops.com) (its "v6"), ported to plain
CSS: no framework, no build step, nothing loaded from the internet. The two are separate copies. When
the site's look changes, port the change here by hand.

## Where things are

`static/styles.css`, in this order: tokens, base, looks, controls, header and page, cameras, recordings,
dialogs. Narrow-screen rules come last.

- **Tokens** hold the raw colours, each once as `light-dark(<light>, <dark>)`, named by role (`--surface`,
  `--text-muted`), never by hue. The few raw colours below them sit on a video picture, which is dark in
  both themes.
- **Looks**: `.slab` (a thick sheet of glass lying on the page), the raised key, the sunken well, and
  `.screen` (a picture let into a slab).
- `static/map.js` draws the survey map behind the page: one still drawing, because the cameras should be
  the only thing moving and the page is often left open.

## Look

- Black, white and grey. Colour comes from the cameras. **Red means recording**; the other red
  (`--danger`) is only for deleting.
- Big Shoulders 900 for titles, Instrument Sans for everything else.
- The page title is just its name. What is happening goes in the line under it and on the pictures.
- A setting shows all its options (`.choice`); no button that cycles through states.
- Small text straight on the page gets a patch of the page's colour behind it (see `.summary`), or the
  map runs through the words.
- Frosted glass (`backdrop-filter`) only on the top bar.
- Sentence case and plain words: "Waiting for motion", not "ARMED". Say what happened and what to do.

## Behaviour

- No component asks which theme is on. The theme follows the device until pinned (`localStorage`
  `theme`, applied by the script in `<head>` before the first paint).
- An area that is dark in both themes sets `data-ground="dark"`.
- Text is at least 4.5:1 against its background, icons and control edges 3:1, in both themes.
- Touch targets are at least 44px on phones. Nothing sideways-scrolls down to 320px.
- Every icon button has a label; every dialog is a `<dialog>`; deleting always asks, with Cancel focused.
- The camera list is polled every 2 seconds: write text through `setText`, so screen readers don't
  repeat it and nothing flickers.
- Needs a browser from mid-2024 or later (`light-dark()`, popovers): Safari 17.5, Chrome 123, Firefox 125.
- `prefers-reduced-motion` stops all animation.
- Bump `?v=` in `index.html` with `APP_VERSION` when a static file changes, or browsers keep the old one.
