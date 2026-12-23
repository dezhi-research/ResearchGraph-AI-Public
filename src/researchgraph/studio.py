"""Local reading state and explicitly authorized research runs for the browser UI."""

import json
import os
import re
import secrets
import sqlite3
import threading
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import Field

from .config import LLM, Research, Settings, StrictModel, Topic, load_settings
from .dashboard import _demo, _linked, _read
from .history import audit_published_reports
from .insights import attach_abstracts
from .pipeline import Pipeline
from .reporting import GuardBusy
from .scheduling import schedule_view, utc_now
from .storage import SQLiteRepository

MODELS = {
    "deepseek-flash": ("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "gpt-4.1-mini": ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gpt-4o-mini": ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY"),
}


class Preferences(StrictModel):
    research: Research
    model: str = "deepseek-flash"
    language: Literal["zh-CN", "en"] = "zh-CN"
    papers: int = Field(default=1, ge=1, le=5)

    def settings(self, base: Settings, ai: bool) -> Settings:
        if self.model not in MODELS:
            raise ValueError("unsupported model")
        provider, endpoint, _ = MODELS[self.model]
        llm = LLM(
            enabled=ai,
            provider=provider,
            model=self.model,
            base_url=endpoint,
            max_input_tokens=8192,
            max_output_tokens=1500,
            max_papers=self.papers,
            run_token_budget=9692 * self.papers,
            max_retries=0,
            language=self.language,
        )
        return Settings(
            research=self.research, ranking=base.ranking, collection=base.collection, llm=llm
        )


class Reading(StrictModel):
    status: Literal["unread", "reading", "read"] = "unread"
    note: str = Field(default="", max_length=8000)
    saved: bool = False


class Refusal(Exception):
    """A fixed, non-sensitive message suitable for the local UI."""

    def __init__(self, message: str, code: str = "refused"):
        super().__init__(message)
        self.code = code


class Studio:
    def __init__(
        self,
        config: Path,
        demo: bool = False,
        *,
        pipeline=Pipeline,
        scheduler=None,
        local_timezone=None,
    ):
        self.config = config.expanduser().resolve()
        self.root = config.parent.resolve()
        self.demo = demo
        self.pipeline = pipeline
        self.scheduler = scheduler
        self.local_timezone = local_timezone
        self.lock = threading.RLock()
        self.busy = False
        self.ticket = secrets.token_urlsafe(24)
        self.known = set()
        self.config_existed = not demo and self.config.exists()
        self.base = load_settings(None if demo or not config.exists() else config)
        data = self.root / "data"
        self.db = data / ("studio-demo.sqlite3" if demo else "studio.sqlite3")
        self.library = data / "researchgraph.sqlite3"
        if (
            _linked(data)
            or _linked(self.db)
            or _linked(self.library)
            or _linked(self.root / "reports")
        ):
            raise ValueError("Linked workspace")
        data.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")
            row = db.execute("SELECT value FROM state WHERE key='profile'").fetchone()
        self.profile_existed = row is not None
        self.has_existing_workspace = (
            self.profile_existed
            or self.config_existed
            or self.library.exists()
            or (self.root / "reports").exists()
        )
        base_model = self.base.llm.model
        self.pref = (
            Preferences.model_validate_json(row[0])
            if row
            else Preferences(
                research=self.base.research,
                language=self.base.llm.language,
                model=base_model if base_model in MODELS else "deepseek-flash",
            )
        )
        self.pref.settings(self.base, False)

    def connect(self):
        db = sqlite3.connect(self.db)
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    def put(self, key, value):
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO state(key,value) VALUES (?,?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def state(self):
        with self.lock:
            issues: list[dict[str, str]] = []
            batches, skipped = (
                (_demo(), 0) if self.demo else _read(self.root / "reports", issues)
            )
            if not self.demo:
                skipped = audit_published_reports(
                    self.root, batches, issues, skipped, strict=False
                )
            if not self.demo and batches and self.library.is_file():
                attach_abstracts(self.root, batches)
            self.known = {p["paper_id"] for b in batches for p in b["items"]}
            with closing(self.connect()) as db:
                rows = dict(db.execute("SELECT key,value FROM state"))
            reading = {
                pid: Reading.model_validate_json(rows["paper:" + pid]).model_dump()
                for pid in self.known
                if "paper:" + pid in rows
            }
            first_run = (
                not self.demo
                and not self.has_existing_workspace
                and not batches
                and not reading
            )
            state = dict(
                batches=batches,
                skipped=skipped,
                issues=issues,
                demo=self.demo,
                key="studio",
                busy=self.busy,
                ticket=self.ticket,
                firstRun=first_run,
                quickDefaults={
                    "research": {
                        "topics": [],
                        "categories": [],
                        "lookback_days": 7,
                        "max_results": 100,
                        "top_k": 20,
                        "min_score": 0.0,
                        "require_core": False,
                    },
                    "model": self.pref.model,
                    "language": self.pref.language,
                    "papers": self.pref.papers,
                },
                reading=reading,
                watch=json.loads(rows.get("watch", "[]")),
                dark=json.loads(rows.get("dark", "false")),
                profile=self.pref.model_dump(mode="json"),
                models={
                    m: dict(
                        provider=v[0],
                        env=v[2],
                        ready=not self.demo and bool(os.getenv(v[2], "").strip()),
                    )
                    for m, v in MODELS.items()
                },
            )
            if not self.demo:
                state["schedule"] = schedule_view(
                    self.root,
                    self.config,
                    self.scheduler,
                    utc_now(),
                    local_timezone=self.local_timezone,
                )
            return state

    def dispatch(self, request):
        if not isinstance(request, dict):
            raise ValueError
        op = request.get("op")
        if op == "state":
            return self.state()
        if op == "sample":
            return {
                "batches": _demo(),
                "skipped": 0,
                "issues": [],
                "demo": True,
                "key": "read-only-fictional-sample",
            }
        if op == "run":
            return self.run(request)
        with self.lock:
            if op == "reading":
                pid = request.get("id")
                if not isinstance(pid, str) or pid not in self.known:
                    raise Refusal("未找到这篇论文，请刷新页面。")
                value = Reading.model_validate(request.get("value"))
                self.put("paper:" + pid, value.model_dump())
            elif op == "watch":
                term, enabled = request.get("term"), request.get("enabled")
                if not isinstance(term, str) or type(enabled) is not bool:
                    raise ValueError
                term = " ".join(unicodedata.normalize("NFKC", term).lower().split())
                if (
                    not 2 <= len(term) <= 80
                    or any(not c.isalnum() and c not in " -" for c in term)
                    or not any(c.isalpha() for c in term)
                ):
                    raise ValueError
                with closing(self.connect()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT value FROM state WHERE key='watch'").fetchone()
                    watch = set(json.loads(row[0])) if row else set()
                    if enabled:
                        watch.add(term)
                    else:
                        watch.discard(term)
                    if len(watch) > 100:
                        raise Refusal("最多关注 100 个词，请先取消部分关注。")
                    db.execute(
                        "INSERT OR REPLACE INTO state(key,value) VALUES ('watch',?)",
                        (json.dumps(sorted(watch), ensure_ascii=False),),
                    )
                return {"watch": sorted(watch)}
            elif op == "theme" and type(request.get("dark")) is bool:
                self.put("dark", request["dark"])
            elif op == "profile":
                self.check_ticket(request)
                pref = Preferences.model_validate(request.get("value"))
                pref.settings(self.base, False)
                self.put("profile", pref.model_dump(mode="json"))
                self.pref = pref
                self.profile_existed = True
                self.has_existing_workspace = True
                self.ticket = secrets.token_urlsafe(24)
                return {
                    "ticket": self.ticket,
                    "profile": pref.model_dump(mode="json"),
                    "firstRun": False,
                }
            elif op == "simple_profile":
                return self._save_simple_profile(request)
            else:
                raise ValueError
        return {"ok": True}

    def check_ticket(self, request):
        if self.busy:
            raise Refusal("已有任务运行中，完成后请刷新。")
        if request.get("ticket") != self.ticket:
            raise Refusal("设置或任务状态已变化，请刷新后重试。")

    def run(self, request):
        with self.lock:
            self.check_ticket(request)
            if self.demo:
                raise Refusal("演示模式不联网。")
            if request.get("confirm") not in ("arxiv", "arxiv+model"):
                raise Refusal("请先确认本次数据发送范围。")
            ai = request["confirm"] == "arxiv+model"
            cfg = self.pref.settings(self.base, ai)
            if ai and not os.getenv(MODELS[self.pref.model][2], "").strip():
                raise Refusal("当前进程没有可用的模型密钥，请配置环境变量后重启。")
            self.ticket = secrets.token_urlsafe(24)
            self.busy = True
        try:
            repo = SQLiteRepository(self.library)
            repo.initialize()
            try:
                result = self.pipeline(self.root, repo, cfg).run()
            except GuardBusy:
                raise Refusal("另一个本地采集或发布正在进行，请稍候刷新。") from None
            if result.report is None:
                diagnostics = getattr(result.batch, "diagnostics", {})
                raw = diagnostics.get("errors", []) if isinstance(diagnostics, dict) else []
                codes = {str(code) for code in raw} if isinstance(raw, list) else set()
                network = any(
                    code in {"timeout", "transport", "http_429"} or code.startswith("http_5")
                    for code in codes
                )
                if network:
                    raise Refusal(
                        "这次采集没有完成，可能是网络或 arXiv 暂时不可用。"
                        "请检查网络后刷新，再确认重试。",
                        "network",
                    )
                raise Refusal(
                    "这次采集没有产生可用日报。请刷新查看批次状态后再确认重试；"
                    "若反复失败，可在研究设置中调整方向关键词。",
                    "collection",
                )
            _, report = result.report
            return dict(
                id=report.run_id,
                incomplete=report.incomplete,
                recommended=len(report.items),
            )
        finally:
            with self.lock:
                self.busy = False

    def _save_simple_profile(self, request):
        """Save the guided fields without exposing or replacing existing advanced settings."""
        name = request.get("name")
        raw_keywords = request.get("keywords")
        top_k = request.get("top_k")
        if not isinstance(name, str):
            raise Refusal("请填写研究方向名称。", "direction_invalid")
        name = " ".join(name.strip().split())
        if not 1 <= len(name) <= 120:
            raise Refusal("研究方向名称需要 1–120 个字符。", "direction_invalid")
        if isinstance(raw_keywords, str):
            raw_keywords = re.split(r"[,，\n]+", raw_keywords)
        if not isinstance(raw_keywords, list) or any(
            not isinstance(term, str) for term in raw_keywords
        ):
            raise Refusal("请填写英文检索词，每行一个。", "direction_invalid")
        keywords = []
        seen = set()
        for raw in raw_keywords:
            term = " ".join(raw.strip().split())
            if not term:
                continue
            if (
                not 2 <= len(term) <= 80
                or not term.isascii()
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+-]*", term) is None
            ):
                raise Refusal(
                    "检索词请使用 2–80 个英文字符（可含空格、点、下划线或连字符）；每行一个。",
                    "direction_invalid",
                )
            key = term.casefold()
            if key not in seen:
                seen.add(key)
                keywords.append(term)
        if not keywords:
            raise Refusal("请至少填写一个英文检索词。", "direction_invalid")
        if len(keywords) > 12:
            raise Refusal(
                "首次设置请最多填写 12 个检索词，先用更少的关键词试一次。", "direction_invalid"
            )
        if type(top_k) is not int or not 1 <= top_k <= 100:
            raise Refusal("推荐篇数请填写 1–100 之间的整数。", "direction_invalid")
        with self.lock:
            self.check_ticket(request)
            if self.has_existing_workspace:
                existing = self.pref.research
                if top_k > existing.max_results:
                    raise Refusal(
                        f"推荐篇数不能超过高级设置中的采集上限 {existing.max_results}。"
                        "请减小推荐篇数，或在研究设置中调整采集上限。",
                        "direction_invalid",
                    )
                previous = existing.topics[0] if existing.topics else None
                changed = bool(
                    previous is None or name != previous.name or keywords != previous.keywords
                )
                if len(existing.topics) != 1 and changed:
                    raise Refusal(
                        "当前已有多个研究方向，简化表单无法无损修改，"
                        "本次没有保存任何更改。请打开完整研究设置。",
                        "advanced_required",
                    )
                if previous is not None and previous.match_all and changed:
                    raise Refusal(
                        "当前方向含关键词组合，简化表单无法无损修改，"
                        "本次没有保存任何更改。请打开完整研究设置。",
                        "advanced_required",
                    )
                value = existing.model_dump()
                value["top_k"] = top_k
                if changed:
                    value["topics"] = [
                        {
                            "name": name,
                            "keywords": keywords,
                            "weight": previous.weight if previous else 1,
                            "role": previous.role if previous else "core",
                            "match_all": previous.match_all if previous else [],
                        }
                    ]
                research = Research.model_validate(value)
            else:
                research = Research(
                    topics=[Topic(name=name, keywords=keywords, weight=1, role="core")],
                    top_k=top_k,
                )
            pref = Preferences.model_validate(
                {**self.pref.model_dump(), "research": research.model_dump()}
            )
            pref.settings(self.base, False)
            self.put("profile", pref.model_dump(mode="json"))
            self.pref = pref
            self.profile_existed = True
            self.has_existing_workspace = True
            self.ticket = secrets.token_urlsafe(24)
            return {
                "ticket": self.ticket,
                "profile": pref.model_dump(mode="json"),
                "firstRun": False,
            }
