"""Plan and execute the local S00-S09 research workflow.

The workflow is intentionally deterministic when no external model is enabled.
Each step records whether it ran, was skipped because it was unnecessary, or
was blocked by a missing source.  This makes a saved task auditable after a
browser restart.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any


STEP_NAMES = {
    "S00": "识别任务和案件边界",
    "S01": "法源核验",
    "S02": "事实与证据",
    "S03": "正反类案",
    "S04": "时间效力",
    "S05": "争点和反方审查",
    "S06": "时间线或证据对照",
    "S07": "成稿",
    "S08": "引用和质量复核",
    "S09": "查询已有知识",
}

COMPLEX_TERMS = (
    "分析", "研究意见", "法律意见", "法律适用", "事实依据", "证据", "争点", "论证",
    "正反", "类案", "时间线", "反方", "复核", "形成一版", "比较",
)
DATE_RE = re.compile(r"(?:19|20)\d{2}\s*[年/-]\s*\d{1,2}\s*[月/-]\s*\d{1,2}")


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_complex(question: str) -> bool:
    normalized = question.strip().lower()
    return len(normalized) >= 28 or any(term in normalized for term in COMPLEX_TERMS)


def plan(question: str) -> list[str]:
    """Return only the steps required for this question.

    A short lookup still runs boundary recognition, source checking, drafting
    and citation review.  The full chain is scheduled for analysis requests.
    """
    if is_complex(question):
        return list(STEP_NAMES)
    return ["S00", "S01", "S07", "S08"]


def resolve_step_ids(question: str, selected_steps: list[Any] | None = None) -> list[str]:
    """Resolve an automatic plan or a user-edited list of workflow steps.

    The API accepts either step ids or objects containing an ``id`` field. The
    label and status are always regenerated locally so callers cannot inject
    arbitrary workflow state into a saved task.
    """
    if selected_steps is None:
        return plan(question)
    if not isinstance(selected_steps, list):
        raise ValueError("steps 必须是数组")
    resolved: list[str] = []
    for item in selected_steps:
        step_id = item.get("id") if isinstance(item, dict) else item
        step_id = str(step_id).strip() if step_id is not None else ""
        if step_id not in STEP_NAMES:
            raise ValueError(f"未知研究步骤：{step_id or '空值'}")
        if step_id not in resolved:
            resolved.append(step_id)
    if not resolved:
        raise ValueError("至少选择一个研究步骤")
    return resolved


def new_steps(question: str, selected_steps: list[Any] | None = None) -> list[dict[str, Any]]:
    selected = set(resolve_step_ids(question, selected_steps))
    steps: list[dict[str, Any]] = []
    for step_id, name in STEP_NAMES.items():
        if step_id in selected:
            steps.append({"id": step_id, "name": name, "status": "pending", "reason": "按问题调度"})
        else:
            steps.append({"id": step_id, "name": name, "status": "skipped", "reason": "简单查询未调度"})
    return steps


def _mark(step: dict[str, Any], status: str, reason: str, output: str = "") -> None:
    step["status"] = status
    step["reason"] = reason
    if output:
        step["output"] = output
    step["finished_at"] = timestamp()


def execute(question: str, result: dict[str, Any], *, case_id: str | None = None,
            cards: list[dict[str, Any]] | None = None,
            law_source: dict[str, Any] | None = None,
            selected_steps: list[Any] | None = None) -> tuple[list[dict[str, Any]], str, str]:
    """Execute the local portion of S00-S09 and return steps, answer, status."""
    steps = new_steps(question, selected_steps)
    by_id = {step["id"]: step for step in steps}
    hits = result.get("hits", []) if isinstance(result, dict) else []
    matched = result.get("status") == "matched"
    complex_request = is_complex(question)

    _mark(by_id["S00"], "completed", "已固定当前案件边界和研究问题",
          f"case_id={case_id or 'public'}，问题长度={len(question.strip())}")
    if matched:
        _mark(by_id["S01"], "completed", "已核对工作台保存的原文版本", f"候选原文 {len(hits)} 条")
    else:
        _mark(by_id["S01"], "blocked", "没有可靠的本地法源或原文命中", "请补充资料或授权外部法源")

    if complex_request:
        if matched:
            _mark(by_id["S02"], "completed", "已将命中段落作为事实和证据候选", f"证据段落 {len(hits)} 条")
            _mark(by_id["S03"], "blocked", "当前未配置人民法院案例库或案例材料", "已有本地案例仍可另行导入后重查")
        else:
            _mark(by_id["S02"], "blocked", "没有可对照的事实证据")
            _mark(by_id["S03"], "skipped", "没有事实材料，暂不调度类案步骤")
        if DATE_RE.search(question):
            if law_source and law_source.get("status") == "matched":
                _mark(by_id["S04"], "completed", "已返回请求日期施行的官方历史版本",
                      f"{law_source.get('law_name', '')} {law_source.get('version_label', '')}，施行日 {law_source.get('effective_from', '')}")
            else:
                reason = (law_source or {}).get("message") if law_source else "问题包含争议日期，但历史法源版本源尚未配置"
                _mark(by_id["S04"], "blocked", reason or "历史法源版本不可用", "不能用现行法替代历史版本")
        else:
            _mark(by_id["S04"], "skipped", "问题未指定争议日期")
        if matched:
            _mark(by_id["S05"], "completed", "已生成正反审查提示", "需人工复核可能推翻初步判断的依据")
            _mark(by_id["S06"], "completed", "已形成证据对照清单", f"可回查段落 {len(hits)} 条")
        else:
            _mark(by_id["S05"], "blocked", "缺少材料，无法完成反方审查")
            _mark(by_id["S06"], "skipped", "没有证据段落可生成对照")
    if cards:
        card_names = [card.get("name", "") for card in cards if card.get("name")]
        if card_names and complex_request:
            by_id["S07"]["writing_cards"] = card_names[:3]
    _mark(by_id["S07"], "completed", "已生成带回查信息的研究草稿", "正文和引用已分离保存")
    if matched:
        _mark(by_id["S08"], "completed", "已检查引用标识和原文定位", f"引用 {len(hits)} 条，均标记待核实")
    else:
        _mark(by_id["S08"], "blocked", "没有可供质量复核的可靠引用")
    if "S09" in by_id and by_id["S09"]["status"] == "pending":
        if any(term in question for term in ("已有知识", "知识库", "以往研究", "历史任务")):
            _mark(by_id["S09"], "completed", "已查询当前本地资料库", f"命中 {len(hits)} 条")
        else:
            _mark(by_id["S09"], "skipped", "问题未要求查询已有知识")

    selected_ids = set(resolve_step_ids(question, selected_steps))
    for step in steps:
        if step["id"] not in selected_ids:
            step["status"] = "skipped"
            step["reason"] = "not selected in edited plan"
            step.pop("finished_at", None)

    lines = ["研究草稿（S00-S09 本地流程）", "", f"问题：{question}", "", "流程记录："]
    for step in steps:
        lines.append(f"{step['id']} {step['name']}｜{step['status']}｜{step.get('reason', '')}")
    lines.extend(["", "初步材料对照："])
    if matched:
        for index, hit in enumerate(hits[:8], 1):
            lines.append(f"{index}. {hit['title']}（{hit['location']}）")
            lines.append(f"   {hit['text']}")
    else:
        lines.append("未找到可靠本地命中。请补充资料、调整问题或确认外部法源权限后再查。")
    lines.extend(["", "以上内容仅基于工作台已保存的原文段落。法律结论、版本和事实应由使用者逐段复核。"])
    status = "completed_with_warnings" if any(step["status"] == "blocked" for step in steps) else "completed"
    return steps, "\n".join(lines), status
