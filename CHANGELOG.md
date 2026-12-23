# Changelog

## Unreleased

### 0.1.0.dev27

- Added a rebuildable single-file fictional demo (`scripts/build_demo.py --out DIR`) with a first-touch explanation, sample-date daily report, recommendation-reason and research-graph entries, browser-only storage disclosure, no server or external assets, and no reads of local reports/config. Studio fresh users can now preview an isolated fictional sample or choose editable cross-disciplinary directions and recommendation counts before the existing explicit arXiv confirmation; advanced settings are preserved and existing users are not forced through onboarding. Empty/failure recovery is shown in-page.
- Fixed guided Studio re-editing to load the saved direction, preserve every non-edited field, route complex multi-topic/match_all profiles or existing YAML/report workspaces to the full editor, and refuse lossy `simple_profile` changes without changing the ticket or database. Advanced-editor handoff keeps the draft through cancel and shows the actual saved keywords in final confirmation; zero-item published reports are distinguished from incomplete, failed, unknown and demo outcomes.
- Added optional Windows Task Scheduler daily collection via `researchgraph schedule` (status, preview, explicit install/enable/disable/remove), with per-config identity, ownership checks, current-user least-privilege execution, missed-run catch-up and a bounded two-retry policy over the existing daily history path.
- Added a bounded, atomic, privacy-safe local run journal under the ignored data directory, with UTC timestamps, outcome/recommended counts, retry/trigger labels, fixed error categories and stale-run recovery.
- Studio now shows local schedule state and recent failure categories without exposing task names/paths or adding browser commands. Static HTML and demo output never query or include Task Scheduler information.
- Fixed installed task startup to use the packaged `researchgraph.cli` module in isolated mode and kept interpreter paths symlink-preserving; extended install verification to execute the generated command against a missing config. Reinstalling an unchanged enabled or disabled task is a no-op, time changes preserve disabled state, ownership checks cover the exact unique action/principal/trigger, stale launchers require an explicit upgrade, and optimistic rechecks reject replaced tasks.
- Isolated schedule journals and locks by opaque normalized config identity, ignored legacy shared journals, and made active invocations keep their own IDs/results during overlap and conflict.
- Resolved Windows task identities through SID comparison or actual NTAccount-to-SID translation in both queries and write guards; short names work without accepting same-name foreign accounts. Disabled installs/updates now register with `-Disable` in one write, and all install/enable/disable/remove writes are read back and must match the requested definition/state or return a non-confirmed error.
- Fixed scheduled-time comparison for native Windows UTC boundaries: complete ISO instants are converted to the system local timezone, timezone-less local boundaries stay wall time, invalid/non-whole-minute values fail closed, and the unregistered trigger is assigned an explicit local `StartBoundary`.

### 0.1.0.dev26

- Added a read-only local history summary, model-free daily collection with verified reuse and resumable publication, and single-day arXiv backfill using the existing SQLite archive.
- Added coverage and missing-date indicators to the library. Past UTC calendar-day collections are labeled and kept out of rolling recommendation trends.
- Serialized all local collection entrances with a shared nonblocking collection lock, so history cannot race ordinary or Studio collection into duplicate requests.
- Added digest/path/date auditing for published report pairs, dated quality issues and distinct input, integrity and quality exit codes. Retry coverage and trend evidence now uses the same run/config identity; earlier partial/truncated reports are superseded only by a strictly later valid complete run with the same identity. No migration is required.
- Allowed an already-finished UTC day at the exact midnight boundary and recorded explicit collection intent in existing diagnostics to distinguish boundary rolling runs from backfills. Legacy ambiguous records remain conservative.
- Fixed second-pass history reuse: legacy intent-less midnight records cannot be reused by later daily or backfill commands, and a report pair being valid no longer clears the ambiguity without window-consistent intent. A later or same-timestamp partial/truncated attempt now blocks reuse of an older complete run in the same identity until a fresh complete publication succeeds.

### 0.1.0.dev25

- Added offline topic evolution for adjacent 7-day and 30-day windows, optional spelling and plural grouping, daily paper evidence, phase filters and research questions grounded in newly matching papers.
- Extended the fictional demo to 60 consecutive days while preserving the original last two weeks. No migration or model access is needed.

### 0.1.0.dev24

- Added offline term discovery from recommended titles and optional abstracts, with two-week coverage checks, version-specific evidence, small-sample warnings and a fictional example.
- Added a separate local watch list to Studio and the static dashboard. Existing collection settings and the paper database schema are unchanged.

### 0.1.0.dev23

- Added a seven-day versus previous-seven-day comparison of keywords in locally recommended papers, with distinct-paper counts, absolute and relative change, small-sample warnings, support lists, independent collection/AI status and explicit UTC cutoffs. No database migration or model access is required.
- Hardened the comparison against changed query lookback lengths, mixed lookback lengths, missing vs zero windows, empty editions masking AI outcomes, and delayed report generation being mistaken for cutoff-day completion.
- Added keyword-evidence completeness checks that retain confirmed hits but suppress changes when breakdown details are missing, malformed or legacy-unknown; distinguished true zero recommendations from zero hits; detected same-length historical backfills relative to report start; and made unreadable day directories a dated quality issue instead of a dashboard failure.
- Rejected empty keyword arrays on reported `keyword-v3` recommendations as a semantic evidence anomaly while retaining legitimate zero-hit terms and historical-ranker uncertainty; blocked comparisons on unconfirmed time anchors and impossible ISO dates; aligned the old daily hotness chart and its tooltips with keyword-evidence quality.
- Added query-scope, ranker-version and threshold-metadata checks, collection-versus-AI state and UTC-day-finality notices, date-level damaged-report warnings, legacy report compatibility and a fourteen-day fictional demo.

### 0.1.0.dev22

- Added a local graph of papers, author names, topics and matched keywords, with draggable nodes, zoom, recentering and a full-library JSON export.
- Added author-name browsing and seven-day keyword counts that distinguish missing reports from zero matches.

### 0.1.0.dev21

- Added a loopback-only workbench with editable research profiles, one-run confirmation for collection and optional model analysis, and a Windows launcher.
- Added private reading status, notes, progress filters and dark mode. Static snapshots and the workbench use separate storage.
- Added offline tests for the local session, duplicate submission protection, profile isolation and mocked report generation.

### 0.1.0.dev20

- Added optional read-only abstract matching and expandable citations from saved analyses.
- Added local keyword counts, an interactive paper graph and filtered CSV export. No new model calls or migrations are required.

### 0.1.0.dev19

- Added a self-contained Chinese dashboard for browsing local recommendations, filtering by topic, saving browser bookmarks and comparing daily briefs. Includes an offline demo and seven-day trend chart. No database migration or model access is required.

### 0.1.0.dev18

- Published a standalone MIT-licensed source snapshot with English and Chinese getting-started guides.
- Added an offline demo, paired example briefs and regression tests for both languages. The demo uses fictional records, temporary SQLite storage and no model.
- Documented security reporting and contribution workflows.

- Added a reproducible, opt-in two-pass arXiv check, archive inspection, isolated wheel installation and offline workflow tests.
- Added Windows and Linux CI definitions and an opt-in public daily brief. Daily runs disable model access and label first sightings in temporary storage.
- Added Chinese setup instructions, contributor checks and release verification notes.
- DeepSeek analysis now validates facts individually, links each retained claim to numbered abstract sentences, and reports rejected positions separately. Previously published batches keep their original presentation.
- Keyword ranking now supports contiguous phrases, core topics and minimum scores. The CLI publishes paired Markdown and JSON reports from frozen SQLite batches.
