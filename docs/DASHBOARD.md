# Governance Dashboard (Phase 7)

Streamlit + Plotly dashboard over the `governance` schema. All data is synthetic, and every policy, team,
threshold and owner shown is fictional. Nothing here describes TikTok's real systems.

## Run

```powershell
.\scripts\dashboard.cmd
```

Opens http://127.0.0.1:8501. Needs `SUPABASE_DB_READONLY_URL` in `.env`, which connects as role `gov_reader`
(read-only, `default_transaction_read_only`, 30 s statement timeout).

### HTML version (no Streamlit, 2026-12-16)

```powershell
.\scripts\web.cmd
```

Opens http://127.0.0.1:8502. Same pages, queries, metrics and charts as the Streamlit app, served as plain
HTML/CSS/JS by a small FastAPI app in `dashboard/web/`. Each page is a JSON view model from
`GET /api/page/<slug>` that `static/app.js` draws (Plotly.js is served locally from the installed `plotly`
package, no CDN). Filters and page settings live in the URL, so every view is a shareable link.

- **Separate app, on purpose.** It is not mounted in the Governance API (`src/api`): its read endpoints need no key,
  and the Governance API stays role-keyed. Reviews still go through the Governance API with the reviewer key, which
  stays on the server; Ask the agents still goes through the n8n webhook and the question cap.
- **Security.** Binds to 127.0.0.1 (refuses another host without `--allow-remote`). Every POST needs the
  `X-Requested-With: tt-dashboard` header and a same-origin `Origin`; CSP `script-src 'self'` (plus Cloudflare Web Analytics'
  beacon host, `static.cloudflareinsights.com`, which reports to `cloudflareinsights.com`) with no inline script; `X-Frame-Options: DENY`; `/api/*` is `no-store`. Filters are checked against allow-lists (bad value: 400).
  Text is drawn with `textContent`; the only server HTML is table markup, escaped in `dashboard/components/tables.py`.
- **States.** Database down: 503 and a retry card. Governance API down: an error card on Human review.
- **Tests.** `tests/test_web.py` (offline: fake store, agents and review API).
- **Not used for hosting.** The hosted site ran this HTML app briefly on 2026-12-16 and was rolled back to Streamlit
  the same day at the owner's request. The HTML app still runs locally with `.\scripts\web.cmd`.

## Pages and the question each answers

| Page | Question | Main views |
|---|---|---|
| Executive overview | What is the current health of the governance operation? | 8 KPIs, operational alerts, performance trend, violation / risk / investigation distributions, violations per 1k transactions by country (drill to sellers) |
| Seller risk | Which sellers need attention, and why? | Ranking (row select opens seller drill), score histogram, category x country heatmap, repeat offenders, transaction anomaly trend, ML performance |
| Product compliance | Which categories and policies carry the risk? | Violations per 1k listings by category (drill to products), high-risk shares, listing trend, type x category heatmap, moderation outcomes, appeal trend |
| Investigations | Are cases closed on time? | 6 KPIs, opened/closed trend, SLA vs 85% target, status, outcomes, case aging, severity bottleneck, investigator table (drill to cases), oldest open cases |
| Operational efficiency | Where does work slow down or fail? | 6 KPIs, processing-time spread, SLA breach by process, team table, queue backlog, workflow by automation level, error trend, root-cause pareto (drill to events) |
| AI automation | Is automation helping, and is AI held to human review? | 7 KPIs, agent run trend, HITL trend, manual vs automated minutes, detection-source precision, model evaluation, automation opportunity |
| Ask the agents | What do the governance agents say about this seller, policy or trend? | Chat with the n8n workflow (webhook, key `GOV_WEBHOOK_KEY` read on the server, n8n address must be on this machine). Each answer shows the agent, intent, recommendation, confidence, tools and evidence from the audit log, and links to its pending review. Suggested questions on an empty chat. The agents only recommend |
| Human review | Which AI recommendations wait for a human decision? | Waiting / critical / oldest wait / override KPIs, review queue (row select opens the decision form), decided reviews, recent agent runs. Decisions go to the Governance API with the reviewer key (`docs/INTEGRATION.md`) |
| Data architecture | What does the data mean and where does it come from? | Ontology, taxonomy, knowledge graph, semantic model, semantic layer, metadata (see below) |

Global filters (sidebar): period preset (30D, 90D, 6M, 12M, YTD, All, Custom), seller ID, product category,
violation type, risk category, investigation status, team. A page shows only the filters it uses. Period and
multi-selects are bound to the URL, so a filtered view can be shared. The seller ID is not put in the URL.

## Data architecture layers

1. **Ontology**: entity graph with cardinality, plus logical rules checked live (exception counts, not repairs).
2. **Taxonomy**: violation type and severity, product category and policy risk, the fictional enforcement ladder
   (levels 4-6 always need a human approver), review priority P1-P4 with seller counts.
3. **Knowledge graph**: subject-predicate-object triples for one seller's latest 12 violations.
4. **Semantic model**: the metric catalog (`dashboard/metrics/catalog.py`): definition, formula, unit, direction,
   source, owner. Every KPI tooltip reads from it.
5. **Semantic layer**: pick data set x metric x dimension. The SQL is composed only from allow-listed fragments in
   `dashboard/metrics/semantic.py`; filter values are bound parameters. The generated SQL is shown.
6. **Metadata**: table list with owners, a live column profile (null share, distinct, min/max, naming-rule
   classification), lineage raw file format -> ETL batch -> table, ETL file log, data-quality flags, load history.

## Code layout

| Layer | Files | Rule |
|---|---|---|
| Data access | `dashboard/queries/db.py`, `sql.py`, `loaders.py`, `profile.py` | Fixed SQL only, `%(name)s` parameters, read-only pool, 10 min cache |
| Metrics / business logic | `dashboard/metrics/catalog.py`, `logic.py`, `semantic.py` | Definitions, thresholds, deltas, alerts, formatting |
| Visualization | `dashboard/components/charts.py` | Plotly figures on the shared tokens |
| UI | `dashboard/components/ui.py`, `dashboard/app_pages/*.py`, `dashboard/app.py` | No SQL in pages |
| HTML app | `dashboard/web/server.py`, `data.py`, `view.py`, `graph.py`, `pages/*.py`, `static/` | JSON view models, no SQL in pages; shared `components/tables.py` |
| Tokens | `dashboard/styles/tokens.py`, `.streamlit/config.toml`, `dashboard/styles/theme.css` | TikTok colours, Apple-style layer; see Design system |

## Design system (TikTok colours × Apple HIG, 2026-12-13)

Colour tokens (light / dark). Pink and cyan are accents only.

| Token | Light | Dark | Use |
|---|---|---|---|
| pink | #FE2C55 | #FF4D6D | first chart series, danger, active nav, primary button |
| pink text | #D3123E | #FF4D6D | pink used as text or button fill in light mode (#FE2C55 is 3.7:1 on white, below AA) |
| cyan | #25F4EE | #25F4EE | second chart series, focus ring; never text on white (1.4:1) |
| ink | #161823 | #F1F1F2 | body text |
| bg / surface | #FFFFFF / #F8F8F9 | #0B0B0F / #121217 | page / sidebar, table header, inputs (dark: smooth near-black, cards #101014) |
| border | #E8E8EA | #24242B | hairlines |
| muted | #6B6B74 | #8A8A94 | labels, axes (5.0–5.8:1) |
| success / warning | #00C566 / #FFB02E | same | fills; light-mode text variants #007A3D / #8A5200 |

- Chart series order: pink, cyan, violet #8B5CF6, amber #FFB02E; grey for secondary or previous data. Risk ladder:
  grey, violet, amber, pink. Horizontal 1 px gridlines only, 12 px muted axis labels, no axis titles, legend top
  right, dark translucent tooltip. `charts.lines(area=True)` adds the 18%-to-0% area gradient.
- Type: system stack (`-apple-system`, SF Pro, Inter, Segoe UI, system-ui; no font downloads), 28/22/17/15/13 px,
  600 headings, tabular numerals on metrics and tables.
- Cards and KPI tiles: 16 px radius, 1 px border, a 1 px shadow in light mode and none in dark, no hover movement.
  Motion is 220 ms `cubic-bezier(.4,0,.2,1)`, off under reduced motion. Controls 10 px radius. The first KPI tile
  carries the pink-to-cyan gradient edge, the only place the gradient appears.
- Glass header and sticky page top bar (`blur(20px) saturate(180%)`); solid sidebar. Active nav item: pink 3 px left bar on
  a pink tint. Focus ring: 2 px cyan, 2 px offset, with an ink halo so it passes 3:1 on white.
- Tables (`ui.table`): 52 px rows; `ui.aligned()` centres codes ≤12 characters, statuses, dates, counts, rates and
  flags, left-aligns names and free text, right-aligns money and values ≥100,000. A card that leads with a table
  centres its 17 px title (and optional caption); chart cards keep the title left.
- Display-only tables render as static HTML (`ui.static_table`) so column titles are centred: `st.dataframe` draws
  its header on a canvas, always left-aligned, with no option to change it. Values are HTML-escaped; text over 40
  characters is clipped to one line with the full text on hover; the header is sticky. These tables lose click-to-sort
  and column resizing. The 3 tables with row selection (seller ranking, investigators, review queue) use the same
  HTML inside a small inline custom component (`st.components.v2`, `tt_select_table` in `ui.py`): clicking a row
  (or Enter/Space on a focused row) selects it, clicking it again clears it; the picked row gets a pink tint and a
  left bar. All tables now centre their column titles (2026-12-14).
- Ask the agents: the person's messages sit on the right, the agents' on the left (CSS on the user avatar).
- KPI labels wrap to two lines instead of ending in "..."; two lines are reserved so values stay level.
- CSS lives in `dashboard/styles/theme.css` (requested explicitly). Its `--tt-*` tokens use CSS `light-dark()`, which
  reads the `color-scheme` Streamlit sets on the app root, so the cards, glass and nav follow the theme the browser
  really shows, including the Settings toggle and the first load. (An earlier version picked colours in Python from
  `st.context.theme`, which can be wrong on the first run and painted white cards on the dark theme.)
- Country columns in the risk segmentation heatmap show ISO alpha-3 codes (IDN, MYS, PHL, SGP, THA, VNM), A-Z with
  UNK (unknown) last; the hover shows the full name (`logic.country_code`, `logic.country_order`).

Known gaps (Streamlit limits, not done): sidebar collapses fully instead of to a 64 px icon rail and does not become
a bottom tab bar on phones; filters stay in the sidebar (the top bar shows the active period and filters as text);
no search box or avatar (the app has no search or users); KPI grid goes 4 → 1 column below 640 px rather than
4 → 2 → 1; dataframe is canvas-drawn, so headers keep left alignment, header text is not uppercase, gridlines are
not hairline-only and there is no 56 px footer with pagination; Plotly legend items are not pills and the tooltip
has no backdrop blur; KPI sparklines are not shown (tiles keep label, value, delta).


### Unslop / anti-slop pass (2026-12-13)

Audited with the `unslop` and `antislop` skills (installed in `~/.claude/skills`). Verdict: light slop, so polish mode
applied: brand palette, layout and type kept, only the audit findings fixed.

- Charts: the bar that needs attention is the accent (pink, which is also the danger colour) and every other bar is neutral
  grey. Before, the problem bar was amber and every other bar pink, so the accent was everywhere. Multi-series charts
  keep the series order pink, cyan, violet, amber.
- Cards: no hover lift (cards are not clickable). Light mode keeps a 1 px shadow; dark mode is flat and gets its depth
  from the card surface step.
- Glass only where content scrolls under it (app header and sticky top bar); the sidebar is a solid surface.
- The pink-to-cyan gradient appears once, as the hero KPI's top edge. Primary buttons darken a step on hover instead of
  turning into the gradient.
- The robot icon for agents became `hub` (a multi-agent workflow), in the nav, empty states and chat avatar.
- Fixed a CSS bug found on the way: `light-dark()` accepts colours only, so the card shadow is now
  `0 1px 2px light-dark(...)` (before, the whole declaration was invalid and dropped).

Kept on purpose, against the skills' defaults, because the brand spec asks for them: the hero gradient edge, glass on
the header and top bar, pill-shaped tags, and the 3 px pink bar on the active nav item (it marks real state).

## Alert rules (`catalog.THRESHOLDS`, fictional)

| Alert | Fires when | Action link |
|---|---|---|
| P1 sellers | any seller at review priority P1 | Seller risk |
| Investigation SLA | closed-on-time share below 85% | Investigations |
| Investigations older than 7 d | any open case older than 7 days | Investigations |
| AI recommendations waiting | any pending human review | AI automation |
| Appeal reversal | reversal rate above 15% on 5+ resolved appeals | Investigations |
| Operational error rate | above 6% | Operations |
| Violation type growth | above +20% vs previous period on a base of 30+ | Product compliance |

## Number rules

- Compact numbers truncate, never round up (999,999 shows 999.9K). Percentages also truncate (95.95% shows 95.9%).
- `—` means no data. A rate below 0.1% shows `<0.1%`.
- Deltas compare with the previous window of equal length. Rates change in percentage points. A count base under 5
  shows "was N" in grey. The "All" preset shows no deltas.
- Lower-is-better metrics invert the delta colour. Neutral volumes stay grey.
- A period bucket cut by the filter window is drawn lighter (bars) or dotted (lines).

## Deviations from the dashboard-design defaults

- Plotly instead of ECharts: the project brief names Plotly.
- Bar and table selections drive drill-downs on the same page. A "Filter to X" button turns an overview selection
  into a global filter.
- `ai_agent_executions` and `human_review_decisions` are empty until the n8n duplicate runs, so the agent KPIs
  show `—` and their charts show empty states.

## Verification (2026-12-13)

- All 54 named queries ran live on `gov_reader`. The slowest was SELLER_RANKING (3.0 s).
- Every page and all six data-architecture layers were driven through the Streamlit agent API with no exception.
  Filter combinations covered: type + risk, team + status, custom 12-day window, empty result, invalid seller ID,
  All preset, category.
- Known totals (`tests/test_dashboard.py`, `GOV_LIVE_TESTS=1`): dashboard KPIs equal independent SQL for sellers,
  products, transactions, violations, high-risk sellers, P1 sellers, open investigations and a filtered window.
- Screenshots were checked at 1440 px (light), 768 px and 375 px.
- Chart and table selections are not exposed by the agent API. Drill-downs were checked in code and in the browser,
  not by automated tests.

- Cards and charts (2026-12-14): cards in one row share a height (`ui.card` defaults to `height="stretch"`) and their
  charts stretch to fill them (`ui.chart` passes `height="stretch"`), so paired cards end level. Charts are transparent
  on the card surface. Bar charts keep numeric-looking buckets ("1", "2", "3-4") as categories. Log axes use
  `charts.log_axis` (full 1-2-5 ticks, flat). Heatmap column names longer than 10 characters wrap onto two lines.
- The hero KPI tile's pink-to-cyan top edge is a `::before` strip; `--tt-grad` is defined on `stApp`, next to
  `--tt-pink` (on `:root` it resolved empty and the edge vanished).
- Theme: `client.toolbarMode = "viewer"` shows the top-right menu with the System / Light / Dark choice and hides the
  developer options. Streamlit has no Python call to switch the theme, so that menu stays the control; theme.css shows
  its button as a 36 px "Theme" button with a contrast icon (same label at every width), with 72 x 64 px theme
  tiles and 40 px Print / Record screen rows. These rules target Streamlit's `stMainMenu*` test ids and may need
  updating after a Streamlit upgrade.
- Tables in narrow cards (under 640 px) use 28 px bars and 8 px cell padding before falling back to scrolling.
- Operational alerts (overview, 2026-12-14): each rule row is a keyed container (`tt_alert_<n>`) styled in theme.css as
  one table: 88 px badges in a fixed 96 px column so every title starts on the same line, 48 px rows with hairlines,
  15 px / 500 titles, muted action links. Streamlit's negative markdown and page-link margins are zeroed inside the
  rows so badge, title and action share one centre line. Under 640 px the action moves under the title.
- The hero gradient edge is drawn only on the page's KPI row; metric grids inside a card (Workflow performance) do not
  get it. `bar_h` reserves `min(1.4, 0.06 * longest_label + 0.12)` of the axis for outside labels, so labels such as
  "3,162 · 62%" fit in a third-width card (2026-12-14).
- Ask the agents: the person's messages read right-aligned next to their avatar on the right, in a bubble as wide as
  the text (up to 80 % of the column, 760 px). Streamlit sets
  `text-align: left` on every element container, so theme.css sets right alignment on all of them inside the person's
  message (`!important`); Streamlit's message backgrounds are unchanged (user request, 2026-12-14).
