# OmniRank

A Forge thin-shell app that ranks OpenRouter LLM candidates by a real-data
"omni value" score built from Artificial Analysis indices and real OpenRouter
prices, presented in a filterable table built from Forge's own components.

Bundle id: `com.tcs.omnirank` · Canonical content: `schemas_db/omnirank/`

This is a Forge **thin shell**: the crate contains no application logic. It
only picks the renderer and calls `forge::start("com.tcs.omnirank")`. The
engine renders the schema-driven layout from `schemas_db/omnirank/` with the
Dioxus system-webview backend (ADR 0052, the only GUI stack); the app's
pages, entities, chains and live-update rules are all JSON content read
through `nosql_orm`.

## Run

```bash
# Dioxus system-webview window (default — the `dioxus-shell` feature)
cargo run -p omnirank

# Universal runner (defaults to dioxus-shell)
cargo run -p forge-runner -- com.tcs.omnirank

# Optional server-rendered mode (engine auto-installs its Axum web shell)
cargo run -p omnirank --no-default-features --features web-server
```

The default feature set enables `dioxus-shell`; `forge::start` selects the
compiled backend, Dioxus. There is no GPUI-specific code in this crate.

## Leaderboard and navigation

Open `/` to go straight to **Leaderboard**. The app claims the root route
instead of using Forge's welcome page. The existing `statistics` screen and
table IDs are unchanged so saved column preferences still apply.

At 1024 px and wider, use the sidebar. Below 1024 px, the sidebar opens
from the header and a bottom bar offers **Leaderboard** and **Settings**.
The Settings button takes the current tab's name and icon while you browse
Account, Appearance or About. Tap it to return to `/settings`, or tap
Leaderboard to return to `/`.

## Content layout

| Path | Purpose |
|---|---|
| `schemas_db/omnirank/manifest.json` | Mist palette, lime accent, app-shell navigation and root route |
| `schemas_db/omnirank/models/Model.json` | 3NF definition of a ranked row |
| `schemas_db/omnirank/data/models.json` | Canonical `models` collection |
| `schemas_db/omnirank/screens/statistics.json` | Leaderboard at `/`: summary cards, provider chart, filters and results table |
| `schemas_db/omnirank/workflows/model/*.json` | `crud` query chain + live-refresh chain |

All reads go through `nosql_orm`; the app crate itself holds no logic.

The former `screens/verified.json` and `screens/sre.json` boot-filter views were
removed: they were keyed on hallucination-rate / SRE-Bench / "verified" fields
that Artificial Analysis does not publish, so keeping them would show fabricated
claims. Their nav entries were removed from the manifest with them.

## Leaderboard interactions

The table is driven by declarative column metadata from the page JSON:

- **Sort** — click any column header; it cycles ascending → descending → off
  and shows ▲ / ▼ in the header.
- **Resize / reorder / hide** — the chip strip above the table has one chip per
  column with an eye (visibility), ◀ / ▶ (position) and − / + (width) control.
  Narrowed columns wrap their text instead of clipping it.
- **Filter** — the search box and provider/quant/price-tier selects both run
  the `model.list` `crud` chain and filter the visible rows immediately. Choose
  the `All …` option in a select to clear that column's filter.
- **Header** — top bar laid out as `◀  OmniRank  Home / <Page>   …   ☾`:
  back button and title with breadcrumbs on the left, light/dark toggle on the
  right. In-page links navigate normally.

## Scoring method (real data only)

Every score field traces to real fetched data. A model is **excluded** unless it
has a real, non-null Artificial Analysis `intelligence_index` — no heuristic
score is ever substituted.

```
aaComposite = Σ(wᵢ · indexᵢ) / Σ(wᵢ)          over the indices the model has
              weights: intelligence 0.40, coding 0.25,
                       agentic 0.20, engineering 0.15   (renormalized over present fields)
omniValueScore = aaComposite / max(blendedPerM, 0.01)^0.25
blendedPerM = 0.90 × cache + 0.05 × prompt + 0.05 × output   ($/M)
```

- Weights are renormalized over the fields actually present, so a model with
  only `intelligence_index` scores exactly that index. Domain-specific AA
  indices (finance, legal, healthcare, ...) are not used in the composite.
- Catalog prices are per-token and converted with `× 1e6` to $/M. The `0.01`
  $/M floor keeps free/zero-price models finite and comparable to the cheapest
  paid models.
- Only `intelligence_index` and `engineering_index` are currently published for
  every scored model; `coding_index` / `agentic_index` are null throughout and
  are emitted only when real (absent otherwise), never estimated.
- There are no IQ, NHR, SRE or "verified" fields: Artificial Analysis publishes
  no such measurement, so those columns were dropped rather than fabricated.

Earlier revisions (preserved in
`docs/decisions/architecture-recommendation-omnirank.md`) ranked by
`iq² · nhr · (1 + sre/50) / √cache_price` over a Vals AI SRE-Bench snapshot.
That formula is superseded: those inputs are not published by Artificial
Analysis and are no longer part of the data. The decision record keeps the
original wording for attribution and history; the contract above is current.

`intelligenceSource` is `artificial-analysis`, and every row carries a
`capturedAt` date labelling when its real data was captured. The canonical
collection is captured on **2026-11-29** (71 rows); the 2026-11-24 capture is
retained only as the tool's fallback snapshot.

## Data source and live refresh

Both inputs come from one real, public, key-free endpoint:

```
GET https://openrouter.ai/api/v1/models
```

- Benchmarks: `benchmarks.artificial_analysis.*` on each model.
- Prices: `pricing.{prompt, completion, input_cache_read}`.

The dedicated AA benchmark endpoint
(`/api/v1/benchmarks?source=artificial-analysis`) returns HTTP 401 without a key
and is **not** used. The embedded AA block on `/models` is the only free real
benchmark source.

`tools/build_models.py` is the authoring-time scorer. The canonical collection
`schemas_db/omnirank/data/models.json` holds 71 rows captured on **2026-11-29** and is
the single source of truth for the published counts and dates. With no `--live`
flag the tool touches no network and is byte-for-byte deterministic: its embedded
`SNAPSHOT_MODELS` is the earlier **2026-11-24** capture, retained for history and
used only as the labelled fallback when a live fetch fails.

```bash
python3 tools/build_models.py                              # deterministic real-data snapshot
python3 tools/build_models.py --live                       # refresh from real OpenRouter data
python3 tools/build_models.py --live --output /tmp/x.json  # write elsewhere
```

The canonical collection was captured from the live fetch on **2026-11-29**: 71
deduped rows, each with a real AA intelligence index and
`capturedAt: "2026-11-29"`. The earlier 2026-11-24 capture is preserved in the
tool's fallback snapshot: of 473 catalog models, 216 carried an AA benchmark
block, 106 had a real intelligence index and 70 remained after deduping
`:batch` score duplicates. That 70-row snapshot is superseded by the 71-row
canonical data. `--live` warns to stderr and falls back to the labelled snapshot
on any fetch failure — it never invents a score.

**Self-update from global data:** the leaderboard's **Refresh live data**
button dispatches the `model.refresh` chain. That chain spawns the builder
with `--live` (fetching the current OpenRouter catalog over HTTPS — the
Python tool has a TLS client, the Forge engine does not), then emits a
`refresh_data` client command. The engine's refresh pump re-resolves
every page's `data_sources` through `SchemaManager`/`nosql_orm`, so the table
updates in place with no restart. All of this is schema-driven: the button,
the chain and the data sources are JSON content; the shell only supplies the
generic reload mechanism.

Runtime filtering is handled by engine `crud` chains plus client-side column
filters. See `docs/decisions/architecture-recommendation-omnirank.md`.

## Install

Prebuilt release artifacts are attached to the GitHub Releases page of this
repository (`.github/workflows/release.yml` publishes them for every `v*`
tag):

| Platform | Artifact | Notes |
|---|---|---|
| Linux | `OmniRank-<v>-x86_64.AppImage`, `omnirank_<v>_amd64.deb` | Needs a WebKitGTK 4.1 desktop (Ubuntu 22.04+, Debian 12+, Fedora 39+). The `.deb` installs `omnirank` and its desktop entry. |
| Windows | `omnirank-windows-x86_64.zip` | Unzip anywhere and run `omnirank.cmd`. |
| macOS | `OmniRank-<v>-macos-universal.dmg` / `.zip` | Universal (Apple Silicon + Intel). Unsigned/not notarized: right-click → Open the first time. |
| Android | `OmniRank-android-aarch64.apk` | Android 9+ (`minSdk` 28). Signed release build when the signing secrets are configured. |

Every desktop package carries the app content under `share/omnirank/` and a
small launcher that seeds it into the platform data directory
(`~/.local/share/com.tcs.omnirank`, `%LOCALAPPDATA%\com.tcs.omnirank`, or
`~/Library/Application Support/...` on macOS) the first time a version runs.
The launcher refreshes definitions on upgrade and never overwrites collected
data.

## Build from source

OmniRank is a thin shell and **does not build alone**: `Cargo.toml` depends on
`../forge`, and `forge` depends on `../../nosql_orm`. Lay the three
repositories out beside each other:

```
forge-workspace/
├── OmniRank/     this repository
├── forge/        https://github.com/rusnakdima/forge
└── nosql_orm/    https://github.com/rusnakdima/nosql_orm
```

```bash
git clone https://github.com/rusnakdima/forge.git forge
git clone https://github.com/rusnakdima/nosql_orm.git nosql_orm
cd OmniRank

cargo run -p omnirank                  # desktop window (Linux: WebKitGTK 4.1 dev packages)
cargo build --release -p omnirank      # release binary at target/release/omnirank
```

`ci/pinned-refs.env` records the engine commits CI builds against. The
packaging actions and the workspace-reconstruction script live in
[forge-ci](https://github.com/TechCraft-Solutions/forge-ci); from a checkout of
it beside this one:

```bash
APP_DIR=. APP_NAME=OmniRank APP_SLUG=omnirank BUNDLE_ID=com.tcs.omnirank \
  bash ../forge-ci/actions/package-linux/package-linux.sh \
  --binary target/release/omnirank --dry-run
```

Android goes through Forge's mobile packaging workspace
(`forge/platforms/mobile/README.md`):

```bash
bash forge/platforms/mobile/scripts/build-app.sh com.tcs.omnirank OmniRank \
  --release --content-dir "$PWD/schemas_db"
```

## Releases and CI/CD

Releases are built by the shared pipeline in
[TechCraft-Solutions/forge-ci](https://github.com/TechCraft-Solutions/forge-ci).
`.github/workflows/release.yml` is a thin caller of its
`app-release.yml@v1`: a `v*` tag builds Linux (AppImage + deb), Windows, macOS
and Android artifacts and publishes them as one GitHub Release; dispatching
the workflow with an existing tag republishes it. The pipeline definition and
the packaging actions live in forge-ci, not here.

The engine repositories are cloned at the refs in `ci/pinned-refs.env`
(`FORGE_REF` / `NOSQL_REF` override them per run).

Actions secrets (Settings → Secrets and variables → Actions):

| Secret | Used by | Purpose |
|---|---|---|
| `ANDROID_KEY_BASE64` | Android | base64 of the release `.jks` keystore |
| `ANDROID_KEY_ALIAS` | Android | key alias inside the keystore |
| `ANDROID_KEY_PASSWORD` | Android | keystore and key password |
| `FORGE_CHECKOUT_TOKEN` | desktop + Android | optional token, only when `forge`/`nosql_orm` are private |
| `WEBHOOK_URL`, `DISCORD_BOT_TOKEN` | Discord announcement | optional; the release post is skipped without them |

Publish the repository and set the secrets in one idempotent pass (requires an
authenticated `gh`, https://cli.github.com):

```bash
scripts/setup-github.sh --keys-file ~/GithubActionKeys.txt
scripts/setup-github.sh --keys-file ~/GithubActionKeys.txt --org my-org
```

The keys file is read locally; each value is piped to `gh secret set` on
stdin and is never printed. `--dry-run` shows the plan without touching
GitHub, and `--secrets-repo ORG/OmniRank` also configures the organization
fork, which does not inherit the original repository's secrets.

## License

MIT - see [LICENSE](LICENSE).
