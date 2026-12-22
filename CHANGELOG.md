# Changelog

## Unreleased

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
