"""Render both files from the same public data, without consulting live state."""

import html
import json
import re
from dataclasses import asdict

from ..analysis.evidence import FACTS
from .labels import label
from .models import ReportData


def json_report(data: ReportData) -> str:
    raw = json.dumps(asdict(data), ensure_ascii=False, indent=2, allow_nan=False)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e") + "\n"


def _text(value: str) -> str:
    # Preserve continuous words and decimal points. Never introduce a new Markdown block.
    safe = html.escape(value, quote=False)
    safe = re.sub(r"[\x00-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]", " ", safe)
    return re.sub(r"[\\\x60*_{}\[\]()#!|~$]", lambda m: "&#" + str(ord(m[0])) + ";", safe)


def _cited_facts(analysis: dict, en: bool) -> list[str]:
    """Use only the public projection. Never recover a withheld quote from the abstract."""
    sources = {s["field"]: s for s in analysis["fact_sources"]}
    citations: dict[str, list] = {}
    for ref in analysis["evidence"]:
        citations.setdefault(ref["field"], []).append(ref["quote"])
    lines = []
    shown = set()
    for key in FACTS:
        values = analysis.get(key)
        if not values:
            continue
        array = isinstance(values, list)
        for i, value in enumerate(values if array else [values]):
            path = f"/{key}/{i}" if array else f"/{key}"
            source = sources[path]
            heading = label(key, en)
            if array:
                heading += f" {i + 1}"
            lines.append(f"- **{heading}**  {_text(value)}")
            for number, quote in zip(source["sentence_ids"], citations[path], strict=True):
                title = f"Sentence {number}" if en else f"摘要第 {number} 句"
                hidden = "Excerpt withheld" if en else "含敏感内容，已隐藏引文"
                if quote is None:
                    detail = hidden
                elif number in shown:
                    detail = "See above" if en else "见上文同一句"
                else:
                    detail = _text(quote)
                    shown.add(number)
                lines.append(f"  - **{title}**  {detail}")
    return lines


def markdown(data: ReportData) -> str:
    en = data.language == "en"
    unknown = "Unknown" if en else "未知"
    q = data.query
    title = "ResearchGraph · Daily research brief" if en else "ResearchGraph · 科研日报"
    lines = [
        f"# {title} · {data.started_at[:10]}",
        "",
        f"**{'Run' if en else '批次'}**  \x60{data.run_id}\x60",
        "",
        f"**{'UTC window' if en else 'UTC 窗口'}**  [{q['window_start']}, {q['window_end']})",
        "",
        f"**{'Coverage' if en else '覆盖'}**  {label(data.coverage, en)} · "
        f"{'Generated' if en else '生成于'} {data.generated_at} · {_text(data.ranker_version)}",
        "",
        "| Measure | Count |" if en else "| 统计项 | 数量 |",
        "|---|---:|",
    ]
    for key, count in data.stats.items():
        lines.append(f"| {label(key, en)} | {count if count is not None else unknown} |")
    lines += [
        "",
        (
            "Raw entries include revisits. Analysis counts cover recommendations only."
            if en
            else "原始条目包括旧文复查。分析状态只统计推荐名单。"
        ),
        "",
    ]
    if data.warnings:
        lines.extend(["## Warnings" if en else "## 注意事项", ""])
        lines.extend("- " + _text(w) for w in data.warnings)
        lines.append("")
    lines += ["## Reading list" if en else "## 推荐阅读", ""]
    if not data.items:
        if data.stats["candidates"]:
            lines.append(
                "No qualifying keyword matches." if en else "没有符合条件的关键词命中。"
            )
        else:
            lines.append("No candidates in this batch." if en else "本批次没有候选论文。")

    def line(zh: str, english: str, value: str):
        lines.append(f"- **{english if en else zh}**  {_text(value)}")

    for item in data.items:
        version = f"v{item['version_no']}" if item["version_no"] else unknown
        title = item["title"] or ("Untitled" if en else "无标题")
        lines.extend([f"### {item['rank']}. {_text(title)}", ""])
        line(
            "来源与版本",
            "Source and version",
            f"{item['source']} {item['paper_id']} · {version} · "
            f"{label(item['via'], en)} · {label(item['discovery_kind'], en)}",
        )
        line("作者", "Authors", ", ".join(item["authors"]) or unknown)
        line("首版", "Published", item["published_at"] or unknown)
        line("更新", "Updated", item["updated_at"] or unknown)
        line(
            "摘要",
            "Abstract",
            ("Available" if en else "可用")
            if item["abstract_available"]
            else label("no_abstract", en),
        )
        for key, caption in (("paper_url", "Article" if en else "原文"), ("pdf_url", "PDF")):
            url = item[key]
            if url:
                lines.append(f"- [{caption}]({url})")
            else:
                lines.append(f"- {caption} · " + ("Unavailable" if en else "无链接"))
        line(
            "得分",
            "Score",
            f"{item['score']} · {item['score_units']} "
            + ("units of 0.0001" if en else "个万分之一分"),
        )
        line("推荐理由与分项", "Why selected and score components", item["reason"])
        line("命中主题", "Matched topics", ", ".join(item["topics"]) or unknown)
        state, reason = item["analysis_state"], item["reason_code"]
        description = label(state, en)
        if reason and reason != state:
            description += " · " + label(reason, en)
        line("分析", "Analysis", description)
        for number, meta in enumerate(item.get("model_attempts", []), 1):
            parts = []
            if finish := meta.get("finish_reason"):
                parts.append(("Finish " if en else "结束原因 ") + finish)
            if error := meta.get("error"):
                parts.append(label(error, en))
            for key, zh, english in (
                ("prompt_tokens", "输入", "Input"),
                ("completion_tokens", "输出", "Output"),
                ("total_tokens", "合计", "Total"),
            ):
                if key in meta:
                    parts.append(f"{english if en else zh} {meta[key]} tokens")
            if parts:
                line(f"模型请求 {number}", f"Model request {number}", " · ".join(parts))
            for issue in meta.get("field_issues", []):
                path = issue["path"]
                expected, actual = label(issue["expected"], en), label(issue["actual"], en)
                detail = (
                    f"{path} expected {expected}, got {actual}"
                    if en
                    else f"{path} 预期 {expected}，实际 {actual}"
                )
                line("字段诊断", "Field diagnostic", f"{detail} ({label(issue['reason'], en)})")
        if quality := item.get("analysis_quality"):
            line(
                "通过引文校验的事实",
                "Facts with verified citations",
                f"{quality['verified_facts']} / {quality['claims']}",
            )
        for ref in item.get("source_excerpts", []):
            if ref["quote"] is None:
                line("含敏感内容，已隐藏引文", "Excerpt withheld", ref["field"])
            elif ref["field"] == "task":
                line("本地摘录 · 研究任务原文", "Local task excerpt", ref["quote"])
            else:
                line("本地摘录 · 方法原文", "Local method excerpt", ref["quote"])
        analysis = item["analysis"]
        if analysis:
            lines += [
                "",
                "#### Abstract-only analysis" if en else "#### 仅摘要分析",
                "",
                (
                    "Claims from the abstract. Check the meaning of each quote manually."
                    if en
                    else "以下陈述来自摘要，逐字引文的语义仍需人工核对。"
                ),
                "",
            ]
            if level := analysis.get("relevance_level"):
                line("AI 相关性判断", "AI relevance assessment", label(level, en))
            compact = analysis.get("fact_sources") is not None
            if compact:
                lines.extend(_cited_facts(analysis, en))
            else:
                for key in FACTS:
                    values = analysis.get(key)
                    if isinstance(values, str):
                        line(label(key, False), label(key, True), values)
                    elif values:
                        for index, value in enumerate(values):
                            line(label(key, False), label(key, True), f"{index} · {value}")
            cited = {
                r["quote"]: label(r["field"].split("/")[1], en)
                for r in analysis["evidence"]
                if compact and r["field"] != "/relevance_level" and r["quote"] is not None
            }
            for ref in analysis.get("source_excerpts") or []:
                if ref["quote"] in cited:
                    continue
                if ref["quote"] is None:
                    line("含敏感内容，已隐藏引文", "Excerpt withheld", ref["field"])
                elif ref["field"] == "task":
                    line(
                        "摘要未核实，研究任务原文",
                        "Task excerpt (summary unavailable)",
                        ref["quote"],
                    )
                else:
                    line(
                        "贡献未核实，方法原文",
                        "Method excerpt (contributions unavailable)",
                        ref["quote"],
                    )
            for ref in analysis["evidence"]:
                if compact and ref["field"] != "/relevance_level":
                    continue
                if ref["quote"] is None:
                    line("含敏感内容，已隐藏引文", "Excerpt withheld", ref["field"])
                elif compact:
                    quote = ref["quote"]
                    if quote in cited:
                        heading = cited[quote]
                        quote = f"See {heading} above" if en else f"见上文「{heading}」的引文"
                    line("相关性判断引文", "Relevance evidence", quote)
                else:
                    line("摘要原文", "Verbatim evidence", f"{ref['field']} — {ref['quote']}")
            if compact:
                dropped = [
                    f"facts[{p.split('/')[-1]}]"
                    for p in analysis["unverified_fields"]
                    if p.startswith("/facts/")
                ]
                if dropped:
                    line(
                        "未采纳的模型条目（下标从 0 开始）",
                        "Excluded model entries (zero-based)",
                        ", ".join(dropped),
                    )
                if "/relevance_level" in analysis["unverified_fields"]:
                    line(
                        "未核实的判断",
                        "Unverified assessment",
                        "Relevance" if en else "研究相关性",
                    )
            else:
                line(
                    "未验证的原字段",
                    "Unverified original fields",
                    ", ".join(analysis["unverified_fields"]) or ("None" if en else "无"),
                )
            lines.append("")
        if item["relevance_source"] == "ai":
            line("AI 推测的研究关联", "AI hypothesis", item["relevance"])
        else:
            line("潜在研究关联", "Potential relevance", item["relevance"])
        for question in item["questions"]:
            if item["question_source"] == "ai":
                line("AI 待验证问题", "AI question to investigate", question)
            else:
                line("模板阅读问题", "Reading question from template", question)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
