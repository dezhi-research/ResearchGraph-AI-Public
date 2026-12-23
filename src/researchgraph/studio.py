"""Local reading state and explicitly authorized research runs for the browser UI."""

import json
import os
import secrets
import sqlite3
import threading
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import Field

from .config import LLM, Research, Settings, StrictModel, load_settings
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
            state = dict(
                batches=batches,
                skipped=skipped,
                issues=issues,
                demo=self.demo,
                key="studio",
                busy=self.busy,
                ticket=self.ticket,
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
                self.ticket = secrets.token_urlsafe(24)
                return {"ticket": self.ticket}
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
                raise Refusal("采集失败，未发布日报。请检查网络，刷新后再试。")
            _, report = result.report
            return dict(id=report.run_id, incomplete=report.incomplete)
        finally:
            with self.lock:
                self.busy = False
