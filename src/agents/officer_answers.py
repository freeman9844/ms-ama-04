"""Typed chat evidence and server-rendered, cited answer blocks."""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.officer_facts import counteroffer, evidence_menu
from agents.officer_topics import scoped
from agents.usd_language import english
from policy.manual import ManualPassage
from shared.money import format_usd
from shared.sellers import USD_CHANNEL_NAMES

PLACEHOLDER = re.compile(r"\[\[e:([A-Za-z0-9_.:-]+)\]\]")
UNAVAILABLE = "The requested evidence is not available."
VERIFICATION_FAILED = "The explanation could not be verified."
_VERDICT = re.compile(
    r"\b(?:(?:approve|decline|reject)\s+(?:the\s+)?(?:full\s+)?(?:loan|request|application)|"
    r"(?:i|we)\s+(?:approve|decline|reject)|defer judgment)\b", re.I,
)
_CURRENCY = re.compile(r"[$%€£₩]|\b(?:dollars?|cents?|USD|percent|percentage)\b", re.I)
_LABELS = {"answer": "Answer", "explanation": "Explanation", "check": "Next check"}


@dataclass(frozen=True)
class EvidenceFact:
    path: str
    value: str | int | float | bool | None
    display: str
    unit: str
    label: str


class AnswerBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["answer", "explanation", "check"]
    text: str = Field(min_length=1, max_length=600)
    evidence_paths: list[str] = Field(max_length=6)


class AnswerDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    blocks: list[AnswerBlock] = Field(min_length=1, max_length=5)


def manual_facts(passages: Sequence[ManualPassage]) -> dict[str, EvidenceFact]:
    return {p.path: EvidenceFact(path=p.path, value=p.id,
                                 display=f"{p.code} {p.title} — {p.heading} (rules {p.rules_version})",
                                 unit="text", label="Policy manual")
            for p in passages}


def answer_facts(snapshot: Mapping[str, Any]) -> dict[str, EvidenceFact]:
    snapshot = scoped(snapshot)
    menu = evidence_menu(snapshot)
    facts: dict[str, EvidenceFact] = {}

    def add(path: str, value: Any, *, metric: str = "") -> None:
        field = path.rsplit(".", 1)[-1]
        name = metric or field
        unit = "text"
        if name.endswith("_cents"):
            if metric and type(value) is float and math.isfinite(value) and value.is_integer():
                value = int(value)
            if value is not None and type(value) is not int:
                raise ValueError("Invalid cent evidence")
            unit = "USD"
        elif type(value) in (int, float):
            if not math.isfinite(value):
                raise ValueError("Invalid numeric evidence")
            if name.endswith(("_ratio", "_share", "_rate_90d")) or name == "assumed_annual_rate":
                unit = "percent"
            elif name.endswith("_pp"):
                unit = "pp"
            else:
                unit = "number"
        elif type(value) is bool:
            unit = "boolean"
        if value is None:
            display = "not recorded"
        elif unit == "USD":
            display = format_usd(value)
        elif unit == "percent":
            display = f"{value * 100:g}%"
        elif unit == "pp":
            display = f"{value:g} pp"
        elif unit == "number":
            display = f"{value:g}"
        elif unit == "boolean":
            display = "yes" if value else "no"
        elif field == "platform":
            display = USD_CHANNEL_NAMES.get(value, "Own store (legacy)" if value == "own_store" else str(value))
        else:
            display = str(value)
        label = menu[path].partition(": ")[0] if path in menu else path.replace("_", " ")
        facts[path] = EvidenceFact(path, value, display, unit, label)

    def walk(path: str, value: Any, *, metric: str = "") -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                if key == "application_id":
                    continue
                context = value.get("field") if key in ("observed", "threshold") else ""
                walk(f"{path}.{key}", child, metric=context if isinstance(context, str) else "")
        elif isinstance(value, (tuple, list)):
            for index, child in enumerate(value):
                walk(f"{path}.{index}", child)
        elif value is None or type(value) in (str, bool, int, float):
            add(path, value, metric=metric)
        else:
            raise ValueError("Invalid chat evidence type")

    for root in ("application", "cashflow", "policy", "marketplace"):
        if isinstance(snapshot.get(root), Mapping):
            walk(root, snapshot[root])
    officer = snapshot.get("officer_decision") or {}
    add("officer_decision.decision", officer.get("decision"))
    add("officer_decision.amount_cents",
        officer.get("amount_cents") if officer.get("decision") in ("approve", "conditional") else None)
    opinion = snapshot.get("agent_opinion") or {}
    current = opinion.get("review_passed") is True and opinion.get("recommendation") in ("approve", "refer", "decline")
    add("agent_opinion.state", "current" if current else "legacy" if opinion.get("state") == "legacy" else "unavailable")
    if current:
        add("agent_opinion.recommendation", opinion["recommendation"])
        for path, line in menu.items():
            if path.startswith(("agent_opinion.claims.", "agent_opinion.officer_checks.")):
                add(path, line.partition(": ")[2])
    for path, value in (
        ("marketplace.available", (snapshot.get("marketplace") or {}).get("available", False)),
        ("marketplace.truncated", (snapshot.get("marketplace") or {}).get("truncated", False)),
        ("cashflow.settlement.available", ((snapshot.get("cashflow") or {}).get("settlement") or {}).get("available", False)),
        ("truncated", snapshot.get("truncated", False)),
    ):
        add(path, value)
    return facts


def _fill(text: str, facts: Mapping[str, EvidenceFact]) -> str:
    return PLACEHOLDER.sub(lambda match: facts[match[1]].display, text)


def validate_draft(
    draft: AnswerDraft, facts: Mapping[str, EvidenceFact], requested: int | None,
) -> list[str]:
    issues: list[str] = []
    for block in draft.blocks:
        refs = block.evidence_paths
        selected = PLACEHOLDER.findall(block.text)
        literal = PLACEHOLDER.sub("evidence", block.text)
        if len(set(refs)) != len(refs):
            issues.append("duplicate_evidence")
        if any(path not in facts for path in refs) or any(path not in refs for path in selected):
            issues.append("invalid_evidence")
            continue
        if "[[" in literal or "]]" in literal:
            issues.append("invalid_placeholder")
        if not english(literal) or re.search(r"\d", literal) or _CURRENCY.search(literal):
            issues.append("literal_value")
        if _VERDICT.search(literal) or counteroffer(block.text, requested):
            issues.append("terms_or_verdict")
        if not refs and block.text != UNAVAILABLE:
            issues.append("missing_evidence")
        if not refs and block.text == UNAVAILABLE:
            if any(path in facts and facts[path].value not in (False, None, "unavailable", "legacy")
                   for path in ("marketplace.available", "cashflow.settlement.available", "agent_opinion.state")):
                issues.append("unsupported_unavailability")
        if not any(path not in facts for path in selected):
            filled = _fill(block.text, facts)
            # Values are already bound to typed USD facts, not arbitrary monetary prose.
            if counteroffer(filled, requested):
                issues.append("terms_or_verdict")
    return list(dict.fromkeys(issues))


def render_draft(draft: AnswerDraft, facts: Mapping[str, EvidenceFact]) -> str:
    if validate_draft(draft, facts, None):
        raise ValueError("Cannot render an unverified draft")
    lines = []
    for block in draft.blocks:
        refs = "; ".join(f"{path}: {facts[path].display}" for path in block.evidence_paths)
        line = f"{_LABELS[block.kind]}: {_fill(block.text, facts)}"
        lines.append(f"{line} ({refs})" if refs else line)
    return "\n".join(lines)
