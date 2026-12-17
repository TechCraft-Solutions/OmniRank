# appearance

The shared appearance settings page (`/appearance`), installed by every app
manifest in the workspace. It carries the three constant sections:

| Section | Choices | Client command |
|---|---|---|
| Mode | Light / Dark / System | `set_color_mode` |
| Palette | App default + the 12 catalogue palettes | `set_palette` |
| Display | Solid / Glass | `set_surface_mode` |

Each control dispatches `ui.command`. The shells treat these commands as
client gestures (not chains) and persist the pick in the per-user preference
document, so no workflow handles them.

The palette buttons are authored here. The catalogue itself lives in Rust
(`forge/src/theme/palettes.rs`, `named_palette_ids`); no content-facing data
source exposes it, so adding a palette to the engine also means adding its
button to this screen.

## Adding your own section

The page renders one card per record of the app's `appearance_sections`
collection (model `AppearanceSection`, provided by this module; records stay
per app). Add records to `schemas_db/<app>/data/appearance_sections.json`:

```json
[
  {
    "id": "branding",
    "title": "Branding",
    "description": "Company colours and logo.",
    "link_text": "Open branding",
    "link_href": "/branding"
  }
]
```

`title` is required; `description`, `link_text` and `link_href` are optional
and render only when set. Records render in file order as a card with a
caption and a link. The card shape is fixed by this page: an app that needs a
different shape shadows the page (below) instead.

## Composition

- Merge precedence (content modules README): the app's own content wins over
  module content by page id, so an app can copy `screens/appearance.json` into
  its `screens/` and edit it freely. That is an override, not a merge.
- `settings.page_contributions` composes onto engine-shipped shared pages.
  While this module claims `/appearance`, the engine's own appearance template
  is not shipped at that route, so a contribution keyed `/appearance` does not
  apply (it is accepted, silently unused).
- `$include` is named in older documents but has no resolver in this engine
  version.
