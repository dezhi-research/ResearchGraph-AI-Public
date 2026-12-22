# Development and verification

Use a Python 3.11 or newer virtual environment as described in the [English](README.md) or [Chinese](README.zh-CN.md) guide. Activate it in a clean checkout. Keep real credentials, private YAML, databases and generated reports outside commits. Synthetic test records must be clearly marked.

```sh
python -m pip install ".[dev]"
python -m pip check
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m build
python scripts/verify_install.py dist
```

Use a fresh output directory containing exactly one wheel and one source archive. The install check inspects both, creates a second environment, installs the wheel outside the repository, and checks the CLI, template and database migrations. Dependency resolution may need a network connection. Tests disable sockets and require no API key.

After editing the package, reinstall it or use `python -m pip install -e ".[dev]"` locally. Cover behavioral changes with offline tests. For model and ranking changes, describe cache compatibility, replay, and how incomplete results appear in both report formats. Record user-visible changes in [CHANGELOG](CHANGELOG.md). See the [release checklist](docs/release.md) for optional network verification. The project uses the [MIT License](LICENSE).

Run `node tests/library.cjs` for the offline keyword, graph ranking and CSV checks. It uses only Node built-ins. Browsing a generated page does not require Node.

## Where to start

| If you change | Start here | Check |
|---|---|---|
| Query handling or version history | `src/researchgraph/collectors/` and `storage/` | A repeated fetch should preserve older observations |
| Scoring | `src/researchgraph/ranking.py` | Explain how overlapping phrases and tie breaks behave |
| Report text or export fields | `src/researchgraph/reporting/` | Compare both languages and JSON with `tests/test_demo.py` |
| Model validation | `src/researchgraph/analysis/` | Exercise malformed replies and budget limits with mock HTTP |

For a bug, describe the expected result and the smallest fictional input that reproduces it. For a new feature, explain which reading or review task it helps with. Small pull requests with one behavioral change are easiest to review. English and Chinese are welcome. Use [private reporting guidance](SECURITY.md) for security issues.

To review a sample, run `python scripts/demo.py .verify/review --language en`. Choose a new directory each time. If a deliberate change affects the example, regenerate the corresponding pair in a new directory and review both files before replacing the checked-in examples.

## 中文贡献说明

欢迎中英文反馈。请使用虚构数据描述复现步骤和预期结果。提交前运行上方测试与格式检查，避免上传私人配置、密钥、本地数据库或真实日报。若更改评分或报告，请核对两种语言的 Markdown 和 JSON，并说明旧批次回放是否受影响。
