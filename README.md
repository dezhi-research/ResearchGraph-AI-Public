![ResearchGraph AI — From arXiv to a ranked daily reading list](docs/assets/cover.svg)

# ResearchGraph AI

**English** · [简体中文](README.zh-CN.md) · [示例日报 / Sample brief](examples/en/brief.md) · [JSON](examples/en/brief.json) · [Contribute](CONTRIBUTING.md)

ResearchGraph AI helps you turn new arXiv papers into a short, explainable daily reading list in your own research direction. Read a daily report, see why each paper matched, follow keyword connections in a research graph, and keep notes beside the paper locally. An ordinary daily run does **not** need a model or API key.

## Experience it first, then decide

You do not need to install anything to read an already-generated demo page. A single local `index.html` works by double-click and from any static-site subpath. It contains sixty days of **fictional** briefs: start with **查看今日示例日报** on the first screen, open **查看推荐理由** to understand one recommendation, or choose **探索研究图谱**. There are no CDN assets, external fonts, server calls or collection/task/model buttons in this demo.

The page uses its actual sample date, not the browser’s current date. All papers, authors and scores are fictional. Favorites and reading notes in a static page belong only to that browser and file location; if browser storage is unavailable, you can keep browsing but your changes may last only for the current visit. The static demo does not read your reports, data directory or configuration.

## Public graph-learning brief

The first public column is **图学习观察 (Graph Learning Watch)**. It uses only the independent `src/researchgraph/public_graph.yaml` and never reads your personal `researchgraph.yaml` or default research profile. Its three core directions are temporal graph learning, link prediction and graph domain adaptation. The default recommendation gate is 6 with at least one core topic hit. The public job keeps using a fresh temporary database, leaves model analysis off, and exports only arXiv metadata plus original-paper links. A day with no qualifying paper is reported honestly as **0 recommendations**; source items are never invented and off-topic papers are not added as filler.

Maintain the column by editing only that public YAML: topics, search terms, categories, lookback window, `min_score`, `require_core` or `top_k`. The configuration is identified in `public-hub.json`, so reports collected or ranked under a different public policy do not produce a definite seven-day comparison. Older public exports without that identifier still import and are handled as their legacy scope. After a separately authorized live collection, run `python scripts/daily_report.py <new-output-directory>` and then `python scripts/build_public_hub.py --brief <public-hub.json> --out <new-empty-directory>`. The page shows the column name, arXiv data source and latest report date.

The public page distinguishes “no search matches”, “candidates but no recommendation”, “inadequate coverage” and an unconfirmed coverage state; a valid zero result is never reported as a collection failure. To compare a published issue over a longer window, run `python scripts/public_window_compare.py --reference <public-hub.json> --out <new-directory>`. It keeps the reference export's `window_end`, changes only the lookback window and writes a plan without networking. Add `--allow-network` only after explicit permission for one collection run; the default configuration and routine entry point remain seven days.

## Use the local workbench

After starting Studio, a first-time visitor chooses **看示例日报** or **设置我的研究方向**. The example opens in its own read-only view and does not read or write real settings, notes or collection data; a **返回首次使用** button returns to the choice. Choosing a direction starts with a few editable, cross-disciplinary English keyword examples or a fully custom direction. The ordinary form asks only for the direction, keywords and number of recommendations; categories, weights, time window, thresholds and model choices stay in advanced settings. Re-editing a saved simple profile starts from those saved values, not the example templates. Multi-topic or keyword-combination configurations go directly to the full editor so they cannot be silently collapsed. Moving a simple draft into advanced settings does not save it or rotate the session ticket, and cancelling returns to the original draft. Existing profiles, YAML files or reports go straight to the normal workbench.

Nothing is sent to arXiv until you open **采集与日报**, review the keywords, categories, time window and the visible **AI off** status, and confirm. A successful first run offers **阅读第一份日报**. A published report with zero recommendations is described as exactly that — a generated report with 0 recommendations, not as a failed or unpublished run; incomplete and unknown coverage have their own messages. Empty results, network problems and storage errors show concrete next actions in the page without automatically repeating the request.

## Where your data goes

- The single-file static demo contains built-in fictional data only. It makes no network requests and reads no local reports, configuration, database or key.
- Studio reads and writes only your project directory: published reports, the local library database and `data/studio.sqlite3` (or the separate demo database). YAML is not rewritten by Studio.
- A plain arXiv collection sends only the confirmed search request. Model analysis is separately opt-in and requires a key in the server process; ordinary daily runs keep it off.
- Notes, bookmarks, theme and the saved research profile remain local. Do not share the private session link, database or reports.

## Release notes (placeholder)

The public website is currently a local preview. The README will list its public URL once it is deployed.

## Developer setup: VS Code, Git, Python and installation

Use this section only if you want to build from source. You need Git, Python 3.11+ and optionally VS Code. Installation may access the package index to download dependencies; the demo commands below then work offline.

[![Offline checks](https://github.com/dezhi-research/ResearchGraph-AI-Public/actions/workflows/ci.yml/badge.svg)](https://github.com/dezhi-research/ResearchGraph-AI-Public/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab)](pyproject.toml)
[![MIT](https://img.shields.io/badge/License-MIT-07836c)](LICENSE)

```sh
git clone https://github.com/dezhi-research/ResearchGraph-AI-Public.git
cd ResearchGraph-AI-Public
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe scripts/build_demo.py --out .verify/demo-site
```

**Linux or macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python scripts/build_demo.py --out .verify/demo-site
```

Open `.verify/demo-site/index.html` by double-click. The output directory must be empty, except that rebuilding an earlier generated `index.html` is allowed; unrelated files are never overwritten. The source tree deliberately does not commit the generated HTML.

## What makes the cut?

The [offline demo](scripts/demo.py) feeds four fictional records into the real collector and ranker. Three match the search. Two pass the default core-topic and score filters.

| Paper | Score | Why |
|---|---:|---|
| Temporal link prediction across cities | **13.8452** | Title phrase +5, abstract phrase +3, topics +5, freshness +0.8452 |
| Graph domain adaptation for road networks | **8.8452** | Title phrase +5, topic +3, freshness +0.8452 |
| Mapping a dynamic graph | Excluded | Only an auxiliary topic matched |
| Forecasting water demand | Excluded | No search term matched |

These scores measure keyword relevance. They say nothing about study quality. [Read the scoring rules](docs/interfaces.md#3-keywordranker-v3).

## Try it offline

Start with Python 3.11+ in the repository root. Installation may download dependencies. After installation the demo runs entirely locally, ignores your personal configuration and writes two files into a **new** directory.

```sh
git clone https://github.com/dezhi-research/ResearchGraph-AI-Public.git
cd ResearchGraph-AI-Public
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe scripts/demo.py .verify/sample
```

**Linux or macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python scripts/demo.py .verify/sample
```

Open `.verify/sample/brief.md` or `brief.json` in the same folder. For Chinese, run the demo again with a fresh path and `--language zh-CN`. Every run has its own ID.

## Start the local workbench

On Windows, double-click [start-studio.cmd](start-studio.cmd) after installing the project in the repository's `.venv`. In an activated environment on any supported platform, run one command.

```sh
researchgraph studio --open
```

Use `researchgraph studio --demo --open` to explore fictional papers with all network runs disabled. Use `--config path/to/researchgraph.yaml` for an existing project. The UI is in Chinese. Keep the terminal open and stop the service with Ctrl+C. Without `--open` the terminal prints a private session link. Keep it on this device.

1. On first use, choose **看示例日报** for the isolated fictional preview or **设置我的研究方向** for the three-field guided form. A fresh guided profile does not inherit the bundled author topic, category, score-filter or keyword-combination defaults. **研究设置** remains the advanced editor for topics, keywords, weights, categories, time window, filters, language, provider model and the paper limit. Saved edits stay in the workbench and leave YAML unchanged; returning users go straight to the normal workbench.
2. **采集与日报** previews what will be sent to arXiv. Each confirmed run collects, ranks and publishes a Markdown/JSON brief. A normal run keeps the model off, even if your CLI configuration enabled it.
3. Optional AI analysis requires explicit opt-in for each run. It uses only supported official endpoints and reads the corresponding API key from the server process environment. Titles, abstracts, research interests and language go to the selected provider and may incur charges. The workbench limits each run to 1–5 papers, 8,192 input and 1,500 output tokens per paper, with no model retries. These are estimates, not billing guarantees.
4. Select a paper to save a note and mark it unread, reading or read. Search includes note text. Filter by reading status or notes. The moon button toggles dark mode.

The service binds only to `127.0.0.1`. Saved profiles, bookmarks, reading state, theme and notes stay in `data/studio.sqlite3`. The demo uses `data/studio-demo.sqlite3`. The workbench reads published reports and corresponding abstracts locally. Do not share session links, databases or personal reports. Static dashboard files keep separate browser-local preferences.

## Browse a local dashboard

After installation, run the following in your activated environment. The dashboard interface is in Chinese. The demo uses sixty days of fictional briefs and needs no credentials.

```sh
researchgraph dashboard --demo --open
```

For your own library, run `researchgraph dashboard --open` beside your existing YAML or pass `--config path/to/researchgraph.yaml`. This reads local `reports/YYYY-MM-DD/<run_id>/report.json` files and writes `reports/library.html`. The demo writes a separate `reports/demo.html`. Omit `--open` to generate without launching a browser.

- Search recommended papers by title, author, topic or scoring reason. The latest recommendation per arXiv ID appears in the library. Each brief retains its own list.
- The seven-day chart ends on the latest batch date in UTC. A dash means no report. Zero means a report with no recommendations.
- Bookmarks use browser storage for the same local file. Clearing browser data, changing profiles or moving the file may lose them.
- Regenerate after adding reports. Exit 3 indicates skipped report folders or failed report-integrity checks. When the companion database is readable, the page also checks its read-only metadata and the saved Markdown/JSON digest, even without `--with-abstracts`. Without a database the legacy report-only view is retained and such verification is unavailable. Keep generated HTML private.

### Abstracts, evidence and paper relationships

```sh
researchgraph dashboard --with-abstracts --open
```

Without the flag, the page uses report JSON and, when available, only non-text run metadata from `data/researchgraph.sqlite3` to audit report integrity and coverage identity. The optional flag additionally reads abstracts; the run, arXiv ID, version and title must match the saved recommendation. Neither mode calls a model. Paper details display existing AI claims with visible report citations. Review the original text before relying on them.

- **研究图谱** opens from navigation or paper details. Drag nodes, pan, zoom or reset. Click an author name, topic or matched keyword to browse papers. Use the page buttons to cycle through groups of seven labels on each side.
- Choose up to six neighbors ranked by shared keywords, then shared topics and recommendation score, or switch to exact author-name overlap ranked by shared names and score. Names may refer to different people. Edges do not imply citations.
- The top 12 terms count unique papers by latest recommendation. The seven days ending on the newest report count distinct paper IDs per term per UTC day. A dash marks missing reports and an asterisk flags partial coverage. These trends describe this library only.
- The recommendation-keyword comparison ends on the UTC day of the newest valid report and compares two adjacent seven-day windows; the window does not follow the browser date. It counts each keyword/paper-ID pair once per window (revision versions do not add papers), and shows both counts, absolute change, relative change, coverage, AI status, small-sample warnings and supporting papers. A missing period shows “no data”, partial coverage shows observed counts; a complete covered zero-hit period shows “0 篇（已确认无命中）” and a complete covered period with no recommended papers shows “0 篇（无推荐论文）”. Keyword evidence comes from each recommendation's `breakdown.keywords`; missing details, malformed structures, unknown legacy provenance and wholly unreadable days are distinguished. The generic parser permits an empty array as a valid zero-hit record; for an item already selected as a recommendation, keyword-v3 requires non-empty hits, so an empty array is a semantic evidence anomaly and suppresses change. Empty lists from historical rankers remain uncertain and conservative. Confirmed hits remain listed, but uncertain evidence suppresses a definite change. A window with damaged or unreadable reports and no valid report shows “数据损坏或不可读，无法统计”, retains known dates/counts, and never says “已观测 0 篇”; the old hotness chart and new comparison share the warning. The old chart evaluates keyword evidence per day: unconfirmed zero hits display `?` instead of a definite zero, confirmed hits remain with the quality marker, and hover text explains it. Count cards and supporting lists follow the same distinctions, never describing an unknown amount as zero. A missing report is not zero; incomplete coverage or scope suppresses a definite comparison. A zero previous count has no percentage. With complete evidence and coverage, a positive previous count and zero current count correctly produces a 100% decrease. Collection coverage and AI completeness are separate. AI counts use real item outcomes from `analysis_counts`: empty editions do not hide successes or failures elsewhere, and “no recommendations” appears only when every valid edition is truly empty. AI states distinguish success, failure/incomplete, explicit disabled, explicit not-requested, unknown and mixed; missing legacy metadata is never inferred as success. Query window length comes from `query.window_start` and `query.window_end`, never equality of absolute rolling dates. The window-end offset from report start time distinguishes normal rolling (equal), historical backfill (earlier) and mixed/invalid time calibration; normal, backfill or mixed time scopes cannot be directly compared, and an unknown time anchor also blocks comparison. Impossible calendar dates such as 2026-02-29, future end times, missing times and reversed windows degrade to unknown. Changed query fingerprints, source, ranker version, lookback length or time anchor, mixed lengths/anchors inside a window, and missing legacy metadata suppress a definite comparison. Cutoff-day ended status uses only reports for that cutoff day, so a delayed older report cannot make a same-day cutoff report look ended; even an ended UTC day remains a snapshot and does not guarantee no later arrivals. Unreadable date directories and corrupt or skipped reports become dated quality issues without preventing other reports from loading; affected windows are not complete. Report-v1 does not record score thresholds, top_k or the core-topic requirement, so the page says those settings cannot be confirmed. Results only describe recommended papers in this local library, not the wider research field.
- **导出全库图谱** saves the deduplicated library as JSON with `schema`, `demo`, `nodes` and `edges`. The file contains IDs, titles, versions, recommendation dates, author names, topics and keywords. Notes, saves, abstracts and model output stay out. Review research interests before sharing.
- **导出清单** saves every page of the current results or bookmarks as UTF-8 CSV. Keep this file private. Abstracts and model outputs are excluded.

## Discover emerging terms offline

Open **新词发现** in the workbench or dashboard. Try `researchgraph studio --demo --open` to inspect fictional evidence for *memory replay* (1 → 4 papers) and *spectral routing* (0 → 3). Expand a candidate to see the supporting versions and excerpts. Follow up to 100 terms in the local workbench or browser. Following leaves collection settings unchanged and makes no model requests.

The view compares adjacent seven-day UTC windows ending on the latest collection start date. Each paper ID contributes its last observed version per window. Rules extract English bigrams, trigrams, acronyms and Chinese fragments from titles and optionally abstracts (static export requires `--with-abstracts`). Exact matches to reported keywords or topics are excluded. The workbench also filters current settings. Bigrams with exactly the same paper support in both windows as a longer trigram are grouped under the longer phrase.

Two current papers qualify a candidate. With at least three, a zero previous count flags a newly observed term. A positive baseline requires at least doubling and a gain of two to flag rapid growth. Flagged terms come first, then net gain, current count and name. Windows with missing coverage, insufficient evidence, no papers or incompatible recorded scope show observations only. Unconfirmed day endings are marked as snapshots. The counts reflect a personal sample and can change with recommendation settings or volume.

## Keep local collection history

Run **researchgraph history** to inspect local coverage and the most recent database attempt offline. It needs no configuration and creates no database. For collection, run **researchgraph init** once and review the YAML research settings. These commands send search terms to arXiv and disable model calls regardless of the YAML model setting.

~~~sh
researchgraph history --daily
researchgraph history --backfill 2026-12-03
~~~

The first command performs one rolling collection. A shared nonblocking collection lock covers ordinary `fetch`/`run`, Studio and both history commands; a concurrent attempt is rejected before a request or batch is created. Repeated runs for the same UTC date and settings verify the existing report or resume a completed acquisition. Partial or truncated acquisitions can be retried: a later complete report with the same UTC date, rolling mode, lookback, source, query fingerprint, ranker version and configuration identity supersedes the earlier incomplete attempt for coverage and trend evidence, while the original files and rows remain. If a later or same-timestamp partial/truncated attempt under that identity is still unresolved, an older complete run is not reused: the command must collect and publish a fresh complete run before it can be reused. A later partial report, a different identity, damaged evidence, missing legacy identity or an unresolved timestamp tie never overrides an earlier complete result. The second command selects one past UTC submission day, including a day whose right endpoint is exactly the current instant, disables older-paper revisits and retains the actual acquisition time. New runs store their collection intent in the existing diagnostics JSON, so no migration is needed. A verified report pair does not by itself establish intent: legacy ambiguous midnight records stay unattributed and cannot establish a trend cutoff until explicit window-consistent evidence exists. Both use the existing paper and version identities. Back up data/ and reports/ together.

The library displays 14-day and 60-day coverage, missing dates and backfill links. Reported run IDs, dates, expected paths and Markdown/JSON digest pairs are audited in read-only mode; missing or damaged published reports are dated quality issues (exit 3) rather than ordinary gaps. Reusing a damaged or missing publication returns 1 without a new request or file write; invalid command input returns 2. Single past calendar-day queries remain available for reading but do not create historical recommendations in trend charts. Other custom windows may prevent comparison. Nothing installs a scheduler unless you explicitly run `schedule install --confirm`. GitHub public briefs use separate temporary databases and seven-day artifacts.

## Optional Windows daily collection

This is Windows Task Scheduler integration for a local installation. It is **off by default**; installing, opening Studio, browsing, `history`, `dashboard`, `schedule status` and `--dry-run` never register a task or collect papers. Do not use it on a shared account without deciding who may read the reports.

In the project's VS Code PowerShell terminal (or after activating the project `.venv`), check the task and preview the next local run:

```powershell
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml status
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml install --at 09:00 --dry-run
```

Review the preview: it shows the absolute YAML and interpreter binding, next local run (and its UTC equivalent), research topics, normalized arXiv title/abstract keywords, categories, lookback and limits. Models are always disabled and no API key is read, even when `llm.enabled` is true in YAML. Only an explicit confirmation writes:

```powershell
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml install --at 09:00 --confirm
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml disable --confirm
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml enable --confirm
.\.venv\Scripts\researchgraph.exe schedule --config .\researchgraph.yaml remove --confirm
```

Use a strict 24-hour local `HH:MM`. The task is per resolved YAML path, belongs to the current user, runs with least privilege and an interactive logon token, and needs no password or administrator rights. It stores the absolute interpreter, config and config directory (the working directory). Before status, preview, install, enable/disable or removal, the tool verifies the exact config identity, current user, limited run level, exactly one action, the interpreter, full argument vector (including the absolute config), working directory, daily trigger and settings. A marker or name alone is never sufficient. The identity check accepts a SID directly, or resolves an observed short or qualified account name to a SID through Windows and requires the exact current SID; failed or foreign resolutions never fall back to matching a name suffix. Extra actions, wrong actions, missing observations, same-name foreign tasks or a task changed between verification reads are refused with no destructive call; an old recognisable launcher is reported as `outdated` and explicit install upgrades it safely. Installation uses a non-force create when absent and does not start collection immediately. Pre-write PowerShell guards repeat the action, identity, privilege, trigger and key-setting checks.

Repeating an install with the same effective daily time and definition is a true no-op: it does not call the scheduler or change the task even when the next calendar date differs. A disabled task stays disabled. Changing the time updates the owned task in one disabled registration (`New-ScheduledTaskSettingsSet -Disable`); there is no temporary enabled state and no second enable/disable write. `enable --confirm` is always the explicit action that enables it. After every write the business layer reads the task again and verifies the expected definition/time/settings/identity and enabled state, or confirms removal; a mismatch or unreadable result is reported as unconfirmed and exits nonzero without retrying the write. Task Scheduler has no atomic compare-and-swap, so a very small race window after the PowerShell guard remains. Removal leaves configuration, reports, databases, notes and the local journal untouched.

The scheduled job calls the same model-free daily collection path as `history --daily`, including the shared collection lock, UTC-day reuse, partial-recovery rules, publication integrity checks, UTC boundary handling and paper-version identity. It uses **the YAML selected at install time**, not Studio's saved research profile in `data/studio.sqlite3`; editing Studio preferences does not change the schedule, and the schedule does not read those preferences. Editing the YAML changes the next run. The task uses Windows local wall-clock time; collection windows and deduplication use UTC. For example, 00:30 in UTC+8 is 16:30 of the previous UTC day. After constructing the native trigger, the PowerShell installer writes a timezone-less local `StartBoundary` so daily repetition keeps the requested local clock. When reading existing tasks, complete Windows ISO timestamps with `Z` or an explicit offset are converted to the system local timezone for that instant before comparing `HH:MM`; a timezone-less timestamp is treated directly as local wall time. Invalid dates, invalid offsets, non-zero seconds or fractional seconds, and malformed values are rejected; all-zero fractional seconds are accepted. The raw boundary remains intact for stability checks. Windows controls daylight-saving transitions, so the UTC hour can move and local wall-clock occurrences can be skipped or repeated; real DST transition behavior is not fully proven by offline tests.

`StartWhenAvailable` lets Windows catch up after a missed trigger, while `IgnoreNew` prevents overlapping task instances. Several missed days produce at most one current rolling collection; the job uses the actual current clock, never fabricates a past start time and never substitutes submission-day backfill for past recommendations. Windows cannot run a task while the user is logged out, the computer is asleep or powered off; this task does not wake the machine. After login Windows may run the missed occurrence according to its settings.

A scheduled run may make up to **two additional whole-run retries** after transient network or arXiv-server failures that exhausted the normal per-request retry budget. All attempts reuse one HTTP lane, so its request interval, existing retry policy and `Retry-After` apply without an extra independent delay. A complete or reused acquisition stops immediately and makes no further request. Invalid configuration/window, a collection-lock conflict, report-integrity conflict, permanent HTTP errors and local errors are not retried. A task-level lock conflict is recorded as `conflict`.

The ignored `data/schedule-state-<opaque-config-id>.json` journal is isolated per normalized config path; configs in the same directory never share results, and the filename/content has no plaintext config path. A legacy shared journal is not attributed to any config. Each journal keeps at most 20 bounded invocation records with UTC start/end, result, attempts, batch ID, recommended count (or explicit unknown), fixed error category and trigger (`unknown` when Windows cannot distinguish normal from missed; retries are marked). It never stores keys, environment variables, configuration text, query text, papers or raw exceptions. Writes are locked and atomically replaced; a damaged journal affects only its config and degrades to “unknown”, never a guessed zero or success. Overlapping invocations keep distinct IDs; an active run is never relabelled interrupted because another invocation hit a lock or configuration error, and each caller reads its own record. Studio's collection-record panel reads only this config's state/local journal and shows task state, local time, next run, last result and recent failures, with preview/enable commands. Static HTML and demo mode never query or include local scheduler information. There is no browser action that registers or runs a system task.

Offline troubleshooting: `schedule status` distinguishes unsupported platform, Task Scheduler query failure, not installed, outdated, untrusted/mismatch, disabled and enabled; `--dry-run` checks configuration and shows the query without writing. Inspect this config's `data/schedule-state-<opaque-config-id>.json` or the Studio panel for a fixed error category. A missing/invalid YAML is reported and never replaced by defaults. After correcting a configuration or expired service issue, use the normal explicit daily history command if you want to run immediately; a run on a later day is not a backfill. The scheduler integration is not available on Linux/macOS, while those platforms retain the CLI, Studio, static dashboard and a clear unsupported status.

## Explore topic evolution

In **新词发现 → 热点演化**, compare adjacent 7-day or 30-day UTC windows, ending on the latest collection start date. Select reported keywords, titles, or titles plus abstracts. Each paper ID counts once per day and independently once per period, retaining the last matching version. Select a date to inspect evidence. Optional grouping matches hyphen/space variants and a small list of regular English plurals.

An emerging term moves from zero to at least three papers. Growth and decline require a change of at least two papers and 50% relative to the previous nonzero count, with at least three on the larger side. Stable terms need three on both sides and no more than 20% change. Other comparable terms remain under observation. Incomplete coverage, missing selected fields, empty samples or incompatible scope suppress classification. Research leads propose questions based on newly matching papers. The counts reflect the personal recommendation sample.

## Track your own topic

Activate your environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash. You can also invoke the installed executable directly. On Windows it is `.\.venv\Scripts\researchgraph.exe`. On Linux it is `.venv/bin/researchgraph`.

```sh
researchgraph init
```

Edit `researchgraph.yaml`. Set `llm.language: en` for English reports. To switch fields, replace the **research** section with your own terms. Here is a small example.

```yaml
research:
  topics:
    - name: Exoplanet atmospheres
      role: core
      weight: 3.0
      keywords: [transmission spectroscopy, exoplanet atmosphere]
  categories: [astro-ph.EP]
  lookback_days: 7
  max_results: 100
  top_k: 10
  min_score: 6.0
  require_core: true
```

```sh
researchgraph run
```

This sends the search terms, categories and time window to arXiv. It reads metadata and abstracts and skips PDF downloads. Open `reports/YYYY-MM-DD/<run_id>/report.md`. A complete search may have zero recommendations. Check coverage first, then inspect your core phrases and minimum score.

| Task | Command | Data access |
|---|---|---|
| Collect a new batch | `researchgraph fetch` | arXiv |
| Inspect the ranking | `researchgraph rank --run-id <UUID>` | Local SQLite |
| Add optional evidence | `researchgraph analyze --run-id <UUID>` | May call a paid model when enabled |
| Publish or verify the brief | `researchgraph report --run-id <UUID>` | Local files and SQLite |

Replace `<UUID>` with the batch ID. Skip analysis to publish after ranking. Publication closes the batch for analysis. With no ID the CLI looks for a compatible batch matching your settings. Pass `--config path/to/researchgraph.yaml` after a subcommand to isolate projects. The database and reports live next to that file.

### Reproducibility and privacy

- **Replay** uses frozen inputs. A fresh `run` creates a new batch. Versions and sightings persist locally across runs.
- **Reports** can reveal research interests. Keep private YAML, databases, credentials and personal briefs out of Git.
- **GitHub Actions** runs offline checks on pushes and pull requests. The [daily workflow](.github/workflows/daily_update.yml) uses temporary storage, public defaults and no model. Scheduled collection requires `ENABLE_DAILY_REPORT=true`. See [verification notes](docs/release.md).
- **Optional analysis** uses abstracts only. Evidence checks can reject unsupported numbers or missing references. Read the original paper before relying on a claim.

### Recover a report locally

Use `researchgraph report --run-id <UUID>` after a write or commit interruption.
This reads frozen data, verifies both files on replay and never calls a provider.
If published files are missing or changed, restore the original pair from backup.
The CLI refuses to overwrite a conflict. Avoid restarting `run` for recovery because
it creates a separate batch and budget.

Exit 0 indicates success, including empty results and disabled analysis. Exit 1
indicates an unavailable operation or an incomplete standalone analysis. Exit 2
indicates invalid arguments or configuration. Exit 3 means a report is available
with incomplete collection or requested analysis. Check stderr for warnings even
when `fetch` returns 0 with partial data. See [command details](docs/interfaces.md#5-cli-和报告).


<details>
<summary>DeepSeek setup, token budgets and evidence checks</summary>

## Optional DeepSeek analysis

Enabling this sends paper titles, abstracts, research interests and language to the provider and may incur charges. Keep the model disabled for offline use. To opt in, edit the existing llm section
of a private configuration before creating a new batch. Set DEEPSEEK_API_KEY
only in the process environment. Never put credentials in YAML or source control.

```yaml
llm:
  enabled: true
  provider: deepseek
  model: deepseek-flash
  base_url: https://api.deepseek.com
  language: zh-CN
  max_papers: 1
  max_retries: 0
  max_input_tokens: 8192
  max_output_tokens: 1500
  run_token_budget: 9692
```

Each new run may incur charges. The request includes the title, abstract, interests
and language. Input budgeting uses UTF-8 bytes plus 128 for framing, an estimate
rather than a billing guarantee. Output uses JSON with thinking disabled.
A semantic assessment is a hypothesis, separate from the keyword score.
The adapter validates up to eight DeepSeek facts individually and accepts up to two
questions. Each fact needs a valid reference to the original abstract. Numeric,
dataset and baseline checks still apply. Malformed items are discarded independently.
For example, model_attempts[].field_issues can identify facts[2].sentence_id
as a boolean without logging its value. Fact indexes start at zero and sentence
numbers start at one. In compact responses, analysis.fact_sources maps each retained
field to its original fact_index and ordered sentence_ids. Rejected facts use /facts/N,
so their positions cannot collide with renumbered findings. Markdown groups claims
with numbered excerpts and displays list items starting at one. Multiple citations
do not establish that every clause follows from the abstract.
Check analysis_quality.verified_facts against claims to
see how many facts passed. A malformed top-level object still fails the request.
The JSON report lists model_attempts with available input, output and total counts.
The CLI prints unknown counts as None. Check output_truncated for an output limit,
invalid_json for malformed model JSON, or invalid_fields for a schema error.
A rejected response is never repaired by guessing missing text.
A response without a supported factual claim is marked no_verified_facts and
is never cached. Local excerpts remain separate. Inspect analysis_quality in
the JSON report for citation counts. An invalid_cache failure blocks reuse and
automatic replacement. Historical reports retain their original status. A positive assessment needs supporting work in the same segment.
If the summary or contributions are missing, the report may show separately labeled
author excerpts. These excerpts do not establish novelty. Existing reports stay frozen.
The app checks verbatim excerpts but cannot verify that every interpretation follows.
See [DeepSeek API documentation](https://api-docs.deepseek.com/quick_start/pricing/).



</details>

## Python entry points

```python
from pathlib import Path
from researchgraph.config import load_settings
from researchgraph.storage import SQLiteRepository

settings = load_settings()  # Or pass a Path to your own YAML file.
store = SQLiteRepository(Path("data/researchgraph.sqlite3"))
store.initialize()
print([topic.name for topic in settings.research.topics])
```

See the [architecture](docs/architecture.md), [configuration contract](docs/interfaces.md),
[database design](docs/database.md) and [verification log](docs/development_log.md).


## Contributing and license

See the [contributor guide](CONTRIBUTING.md), [changelog](CHANGELOG.md) and [security policy](SECURITY.md). The software is distributed under the [MIT License](LICENSE). Papers and third-party content retain their own terms.

Thank you to arXiv for use of its open access interoperability.
