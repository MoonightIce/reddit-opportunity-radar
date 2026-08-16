from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url
from .storage import write_json


FORMAL_SELECTION_ACTIONS = frozenset({"validate", "prototype"})
FORBIDDEN_MARKERS = (
    "tbd",
    "placeholder",
    "to be determined",
    "unknown",
)
COMPLETED_EXPERIMENT_MARKERS = (
    "completed",
    "already ran",
    "already run",
    "executed",
    "results show",
    "participants enrolled",
    "conducted successfully",
)


class ValidationPackError(ValueError):
    pass


@dataclass(frozen=True)
class ValidationPack:
    pack_id: str
    card_id: str
    cluster_id: str
    review_action: str
    reviewed_at: str
    batch_id: str
    direction_title: str
    target_user: str
    suspected_buyer: str
    repeated_workflow: str
    core_pain: str
    current_workaround: str
    alternatives: tuple[str, ...]
    unmet_need: str
    mvp_hypothesis: str
    evidence: tuple[dict[str, Any], ...]
    counterevidence_and_risks: tuple[dict[str, Any], ...]
    validation_questions: tuple[str, ...]
    experiment: dict[str, Any]
    pass_criteria: tuple[dict[str, Any], ...]
    fail_criteria: tuple[dict[str, Any], ...]
    stop_conditions: tuple[dict[str, Any], ...]
    distribution_channels: tuple[dict[str, Any], ...]
    compliance_and_platform_dependencies: tuple[str, ...]
    willingness_to_pay_boundary: str
    next_step: str
    status: str
    traceability: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "card_id": self.card_id,
            "cluster_id": self.cluster_id,
            "review_action": self.review_action,
            "reviewed_at": self.reviewed_at,
            "batch_id": self.batch_id,
            "direction_title": self.direction_title,
            "target_user": self.target_user,
            "suspected_buyer": self.suspected_buyer,
            "repeated_workflow": self.repeated_workflow,
            "core_pain": self.core_pain,
            "current_workaround": self.current_workaround,
            "alternatives": list(self.alternatives),
            "unmet_need": self.unmet_need,
            "mvp_hypothesis": self.mvp_hypothesis,
            "evidence": list(self.evidence),
            "counterevidence_and_risks": list(self.counterevidence_and_risks),
            "validation_questions": list(self.validation_questions),
            "experiment": self.experiment,
            "pass_criteria": list(self.pass_criteria),
            "fail_criteria": list(self.fail_criteria),
            "stop_conditions": list(self.stop_conditions),
            "distribution_channels": list(self.distribution_channels),
            "compliance_and_platform_dependencies": list(self.compliance_and_platform_dependencies),
            "willingness_to_pay_boundary": self.willingness_to_pay_boundary,
            "next_step": self.next_step,
            "status": self.status,
            "traceability": self.traceability,
        }


@dataclass(frozen=True)
class PackSet:
    packs: tuple[ValidationPack, ...]
    selected_card_ids: tuple[str, ...]
    batch_id: str
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "packs": [pack.to_dict() for pack in self.packs],
            "selected_card_ids": list(self.selected_card_ids),
            "batch_id": self.batch_id,
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class GateResult:
    passed: bool
    errors: tuple[str, ...]
    selected_card_ids: tuple[str, ...]
    pack_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_passed": self.passed,
            "selected_card_ids": list(self.selected_card_ids),
            "pack_count": self.pack_count,
            "errors": list(self.errors),
        }


def build_validation_packs(
    cards: list[dict[str, Any]],
    review_decisions: list[dict[str, Any]] | dict[str, Any],
    review_summary: dict[str, Any],
) -> PackSet:
    """Build planned validation packs from the formal review seam."""
    decisions = _decision_rows(review_decisions)
    selected_decisions = [
        decision
        for decision in decisions
        if _text(decision.get("action")) in FORMAL_SELECTION_ACTIONS
    ]
    selected_card_ids = tuple(
        _text(decision.get("card_id"))
        for decision in selected_decisions
        if _text(decision.get("card_id"))
    )
    cards_by_id = {
        _text(card.get("card_id")): card
        for card in cards
        if _text(card.get("card_id"))
    }
    packs: list[ValidationPack] = []
    batch_ids: set[str] = set()
    for decision in selected_decisions:
        card_id = _text(decision.get("card_id"))
        card = cards_by_id.get(card_id)
        if not card:
            continue
        batch_id = _card_batch_id(card)
        if batch_id:
            batch_ids.add(batch_id)
        packs.append(_build_pack(card, decision, batch_id))

    summary_batch = _text(review_summary.get("batch_id"))
    if summary_batch:
        batch_ids.add(summary_batch)
    batch_id = next(iter(batch_ids)) if len(batch_ids) == 1 else summary_batch
    return PackSet(
        packs=tuple(packs),
        selected_card_ids=selected_card_ids,
        batch_id=batch_id,
        limitations=(
            "Planned validation only; no interviews, landing page, concierge trial, or payment test has been executed.",
            "Reddit score, comments, and heat are not willingness-to-pay evidence.",
            "Recruitment is opt-in only; no unauthorized Reddit outreach is performed.",
        ),
    )


def validate_pack_set(
    pack_set: PackSet,
    cards: list[dict[str, Any]],
    review_decisions: list[dict[str, Any]] | dict[str, Any],
    review_summary: dict[str, Any],
) -> GateResult:
    """Fail closed unless every selected review direction has a complete pack."""
    errors: list[str] = []
    decisions = _decision_rows(review_decisions)
    decision_by_id: dict[str, dict[str, Any]] = {}
    duplicate_decisions: set[str] = set()
    for decision in decisions:
        card_id = _text(decision.get("card_id"))
        if card_id in decision_by_id:
            duplicate_decisions.add(card_id)
        decision_by_id[card_id] = decision

    selected_ids = tuple(
        sorted(
            card_id
            for card_id, decision in decision_by_id.items()
            if _text(decision.get("action")) in FORMAL_SELECTION_ACTIONS
        )
    )
    if duplicate_decisions:
        errors.append(f"duplicate review decision card_id values: {sorted(duplicate_decisions)}")
    if not 1 <= len(selected_ids) <= 3:
        errors.append(f"selected validate/prototype count must be 1-3; found {len(selected_ids)}")
    summary_selected = tuple(sorted(_string_list(review_summary.get("selected_card_ids"))))
    if summary_selected != selected_ids:
        errors.append(
            f"review summary selected ids do not match decisions; expected {list(selected_ids)}, found {list(summary_selected)}"
        )
    if review_summary.get("gate_passed") is not True:
        errors.append("review summary Gate must be passed")

    cards_by_id: dict[str, dict[str, Any]] = {}
    for card in cards:
        card_id = _text(card.get("card_id"))
        if card_id in cards_by_id:
            errors.append(f"duplicate card_id in cards: {card_id}")
        cards_by_id[card_id] = card

    packs_by_id: dict[str, ValidationPack] = {}
    for pack in pack_set.packs:
        if pack.card_id in packs_by_id:
            errors.append(f"duplicate pack card_id: {pack.card_id}")
        packs_by_id[pack.card_id] = pack
    pack_ids = set(packs_by_id)
    if pack_ids != set(selected_ids):
        errors.append(
            f"pack/card coverage mismatch; missing {sorted(set(selected_ids) - pack_ids)}, extra {sorted(pack_ids - set(selected_ids))}"
        )
    if tuple(sorted(pack_set.selected_card_ids)) != selected_ids:
        errors.append("PackSet selected_card_ids do not match review decisions")
    if _text(pack_set.batch_id) and _text(review_summary.get("batch_id")) != pack_set.batch_id:
        errors.append("PackSet batch_id does not match review summary")

    for card_id in selected_ids:
        pack = packs_by_id.get(card_id)
        card = cards_by_id.get(card_id)
        decision = decision_by_id.get(card_id)
        if not pack or not card or not decision:
            continue
        errors.extend(_validate_pack(pack, card, decision, pack_set.batch_id))

    return GateResult(
        passed=not errors,
        errors=tuple(errors),
        selected_card_ids=selected_ids,
        pack_count=len(pack_set.packs),
    )


def write_validation_outputs(
    pack_set: PackSet,
    gate: GateResult,
    output_dir: Path,
) -> Path:
    """Publish manifest, index, and per-card JSON/Markdown atomically."""
    if not gate.passed:
        raise ValidationPackError("cannot publish a failed validation-pack Gate")
    output_dir = Path(output_dir)
    if os.path.lexists(output_dir):
        raise ValidationPackError(
            f"validation output directory already exists; refusing to overwrite: {output_dir}"
        )
    parent = output_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.staging-", dir=str(parent)))
    files = ["manifest.json", "index.md"]
    try:
        for pack in sorted(pack_set.packs, key=lambda item: item.card_id):
            files.extend([f"{pack.card_id}.json", f"{pack.card_id}.md"])
        manifest = {
            "batch_id": pack_set.batch_id,
            "gate_passed": gate.passed,
            "selected_card_ids": list(gate.selected_card_ids),
            "pack_count": len(pack_set.packs),
            "limitations": list(pack_set.limitations),
            "files": files,
            "errors": list(gate.errors),
        }
        write_json(staging / "manifest.json", manifest)
        (staging / "index.md").write_text(_render_index(pack_set, gate), encoding="utf-8")
        for pack in sorted(pack_set.packs, key=lambda item: item.card_id):
            write_json(staging / f"{pack.card_id}.json", pack.to_dict())
            (staging / f"{pack.card_id}.md").write_text(
                render_validation_pack_markdown(pack), encoding="utf-8"
            )
        if os.path.lexists(output_dir):
            raise ValidationPackError(
                f"validation output directory appeared during publish; refusing to overwrite: {output_dir}"
            )
        os.replace(staging, output_dir)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return output_dir


def render_validation_pack_markdown(pack: ValidationPack) -> str:
    lines = [
        f"# Validation Pack: {pack.direction_title}",
        "",
        f"- Pack: `{pack.pack_id}`",
        f"- Card: `{pack.card_id}`",
        f"- Cluster: `{pack.cluster_id}`",
        f"- Action: `{pack.review_action}`",
        f"- Batch: `{pack.batch_id}`",
        f"- Status: `{pack.status}`",
        "",
        "## Direction",
        "",
        f"- Target user: {pack.target_user}",
        f"- Suspected buyer: {pack.suspected_buyer}",
        f"- Repeated workflow: {pack.repeated_workflow}",
        f"- Core pain: {pack.core_pain}",
        f"- Current workaround: {pack.current_workaround}",
        f"- Alternatives: {', '.join(pack.alternatives)}",
        f"- Unmet need: {pack.unmet_need}",
        f"- MVP hypothesis: {pack.mvp_hypothesis}",
        "",
        "## Evidence",
        "",
    ]
    for item in pack.evidence:
        query = item.get("original_query") or item.get("discovery_method")
        lines.extend(
            [
                f"- {item['url']} ({item['subreddit']})",
                f"  - Summary: {item['short_summary']}",
                f"  - Channel/query: {item['channel']} / {query}",
                f"  - Signal: {item['signal_contribution']}",
                f"  - Why selected: {item['why_selected']}",
            ]
        )
    lines.extend(["", "## Counterevidence and risks", ""])
    for item in pack.counterevidence_and_risks:
        lines.append(f"- {item['risk']} (ref: {item.get('source_ref') or item.get('uncertainty')})")
    lines.extend(["", "## Validation questions", ""])
    lines.extend(f"{index}. {question}" for index, question in enumerate(pack.validation_questions, 1))
    lines.extend(["", "## Planned experiment", "", f"- Type: {pack.experiment['type']}"])
    for key in ("hypothesis", "audience", "recruitment_channel", "steps", "timebox_days", "sample_size", "success_metrics", "cost_time_boundary"):
        value = pack.experiment[key]
        lines.append(f"- {key}: {value}")
    lines.extend(["", "## Pass criteria", ""])
    lines.extend(_render_metric(item) for item in pack.pass_criteria)
    lines.extend(["", "## Fail criteria", ""])
    lines.extend(_render_metric(item) for item in pack.fail_criteria)
    lines.extend(["", "## Stop conditions", ""])
    lines.extend(_render_metric(item) for item in pack.stop_conditions)
    lines.extend(["", "## Distribution channels", ""])
    lines.extend(f"- {item}" for item in pack.distribution_channels)
    lines.extend(["", "## Compliance and platform dependencies", ""])
    lines.extend(f"- {item}" for item in pack.compliance_and_platform_dependencies)
    lines.extend(
        [
            "",
            "## Willingness-to-pay boundary",
            "",
            pack.willingness_to_pay_boundary,
            "",
            "## Next step",
            "",
            pack.next_step,
            "",
            "## Traceability",
            "",
            f"- {pack.traceability}",
            "",
            "This pack is planned only. No experiment has been executed.",
            "",
        ]
    )
    return "\n".join(lines)


def build_validation_pack(cards: list[dict[str, Any]], limit: int = 3) -> str:
    """Legacy Markdown helper retained for pre-NAN-65 callers."""
    selected = cards[:limit]
    lines = [
        f"# Validation Pack - {date.today().isoformat()}",
        "",
        "Use this pack only after manual review selects candidate directions for validation.",
        "Do not start full product development until a direction passes validation.",
        "",
    ]

    if not selected:
        lines.extend(
            [
                "No candidate directions selected yet.",
                "",
                "Next step: complete the opportunity-card review and select 1-3 directions.",
                "",
            ]
        )
        return "\n".join(lines)

    for index, card in enumerate(selected, start=1):
        title = card.get("title", "Untitled direction")
        evidence = card.get("evidence", [])
        lines.extend(
            [
                f"## {index}. Validate: {title}",
                "",
                f"- Target user: {card.get('target_user', 'unknown')}",
                f"- Current workaround: {card.get('current_workaround', 'Needs manual review')}",
                f"- Core pain: {card.get('core_pain', 'Needs manual review')}",
                f"- MVP hypothesis: {card.get('mvp_hypothesis', 'Needs manual review')}",
                "",
                "### Evidence",
                "",
            ]
        )
        if evidence:
            for item in evidence:
                url = item.get("url", "")
                subreddit = item.get("subreddit", "")
                lines.append(f"- {url} ({subreddit or 'unknown subreddit'})")
        else:
            lines.append("- Add at least 3-5 independent evidence links before validation.")

        lines.extend(
            [
                "",
                "### Validation Questions",
                "",
                "1. Who experiences this workflow pain most often?",
                "2. How frequently does the current workaround happen?",
                "3. What existing tool or process fails, and why?",
                "4. What would make the user switch to a focused solution?",
                "5. Would the user pay for this, and what budget already exists?",
                "",
                "### Pass threshold",
                "",
                "- 5+ independent evidence links show the same workflow pain.",
                "- 3+ target users confirm the workaround and pain.",
                "- At least one user already pays for a poor substitute.",
                "- A narrow MVP can be described in one sentence.",
                "- A reachable distribution channel is identified.",
                "",
                "Pass if at least two threshold items are true and no compliance override applies.",
                "",
                "### Fail threshold",
                "",
                "- Evidence is mostly generic complaint language.",
                "- Target users are too broad.",
                "- Workaround is unclear.",
                "- Solution requires unapproved platform access or regulated advice.",
                "- Willingness to pay is absent after direct validation.",
                "",
            ]
        )

    return "\n".join(lines)


def write_validation_pack(cards: list[dict[str, Any]], output_path: Path, limit: int = 3) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(build_validation_pack(cards, limit), encoding="utf-8")


def _build_pack(card: dict[str, Any], decision: dict[str, Any], batch_id: str) -> ValidationPack:
    card_id = _text(card.get("card_id"))
    cluster_id = _text(card.get("cluster_id"))
    workflow = _text(card.get("repeated_workflow")) or "focused workflow"
    target_user = _text(card.get("target_user")) or "the reviewed workflow owner"
    profile = _profile_for(card, workflow, target_user)
    evidence = tuple(_select_evidence(card.get("evidence", []), workflow))
    source_ref = cluster_id or card_id
    risks = tuple(
        {
            "risk": risk,
            "source_ref": source_ref,
        }
        for risk in profile["risks"]
    )
    return ValidationPack(
        pack_id=f"pack-{card_id}",
        card_id=card_id,
        cluster_id=cluster_id,
        review_action=_text(decision.get("action")),
        reviewed_at=_text(decision.get("reviewed_at")),
        batch_id=batch_id,
        direction_title=_text(card.get("title")) or f"{target_user}: {workflow}",
        target_user=target_user,
        suspected_buyer=profile["suspected_buyer"],
        repeated_workflow=workflow,
        core_pain=_text(card.get("core_pain")) or profile["core_pain"],
        current_workaround=_text(card.get("current_workaround")) or profile["current_workaround"],
        alternatives=tuple(_string_list(card.get("alternatives")) or profile["alternatives"]),
        unmet_need=_text(card.get("unmet_need")) or profile["unmet_need"],
        mvp_hypothesis=_text(card.get("mvp_hypothesis")) or profile["mvp_hypothesis"],
        evidence=evidence,
        counterevidence_and_risks=risks,
        validation_questions=tuple(profile["validation_questions"]),
        experiment=profile["experiment"],
        pass_criteria=tuple(profile["pass_criteria"]),
        fail_criteria=tuple(profile["fail_criteria"]),
        stop_conditions=tuple(profile["stop_conditions"]),
        distribution_channels=tuple(profile["distribution_channels"]),
        compliance_and_platform_dependencies=tuple(profile["compliance"]),
        willingness_to_pay_boundary=profile["willingness_to_pay_boundary"],
        next_step=profile["next_step"],
        status="planned",
        traceability={
            "review_decision_id": card_id,
            "card_id": card_id,
            "cluster_id": cluster_id,
            "source_batch_id": batch_id,
            "card_source": "opportunity_cards.json",
            "review_source": "review/review-decisions.json",
            "review_summary_source": "review/review-summary.json",
        },
    )


def _profile_for(card: dict[str, Any], workflow: str, target_user: str) -> dict[str, Any]:
    if workflow == "document_chasing" and "bookkeeping" in target_user.lower():
        return _bookkeeping_profile()
    if workflow == "invoicing" and "freelance" in target_user.lower():
        return _freelance_profile()
    buyer = f"The owner responsible for {workflow.replace('_', ' ')} in {target_user}."
    return _generic_profile(workflow, target_user, buyer)


def _bookkeeping_profile() -> dict[str, Any]:
    return {
        "suspected_buyer": "Small bookkeeping practice owner or operations lead responsible for monthly client document collection.",
        "core_pain": "Monthly client document collection repeatedly blocks reconciliation and creates manual reminder work.",
        "current_workaround": "Email reminders, spreadsheets, folders, and manual matching of receipts and statements.",
        "alternatives": ["Email and spreadsheet process", "Accounting portal or practice-management SaaS"],
        "unmet_need": "A status-only request and reminder workflow that coordinates missing documents without storing client files.",
        "mvp_hypothesis": "A two-week opt-in tracker for request status and reminders can reduce monthly chasing without giving accounting advice or storing source documents.",
        "risks": [
            "Client financial and identity data must not be copied into the MVP; only request status should be tracked.",
            "Existing portals and accounting SaaS may already cover reminders for some practices.",
            "The MVP must not provide accounting advice or infer document contents.",
        ],
        "validation_questions": [
            "How many client document requests recur in a typical month, and which statuses are hardest to track?",
            "Which reminder and matching steps are currently done by email, spreadsheet, or portal?",
            "Would the practice provide an anonymized request-status workflow for an opt-in two-week trial?",
            "What current portal or accounting tool is paid for, and what remains manual?",
        ],
        "experiment": {
            "type": "problem interviews plus opt-in concierge document-request tracker rehearsal",
            "hypothesis": "Small bookkeeping practices will confirm recurring monthly chasing and test a status-only reminder flow without sharing original documents.",
            "audience": "Small bookkeeping practice owners or operations leads who manage monthly client requests.",
            "recruitment_channel": ["Opt-in professional bookkeeping communities", "referrals from bookkeeping operators"],
            "steps": [
                "Run five consented problem interviews using a script focused on frequency, status, and current tools.",
                "Ask up to three practices to provide anonymized request-status examples only.",
                "Rehearse a two-week concierge tracker for request status and reminders; do not ingest documents.",
                "Record metric evidence and stop if any participant asks to share source files.",
            ],
            "timebox_days": 14,
            "sample_size": {"problem_interviews": 5, "concierge_practices": 3},
            "success_metrics": ["At least 3 of 5 interviews confirm monthly recurring chasing.", "At least 2 of 3 practices opt into the status-only rehearsal."],
            "cost_time_boundary": "Two weeks and no more than 12 person-hours; use manual spreadsheets or a local status log, with no document storage or paid acquisition.",
            "status": "planned",
        },
        "pass_criteria": [
            {"metric": "interviewees confirming monthly recurring document chasing", "operator": ">=", "threshold": "3/5", "evidence_required": "timestamped consented interview notes"},
            {"metric": "practices willing to provide an anonymized request-status workflow", "operator": ">=", "threshold": "2/5", "evidence_required": "explicit opt-in recorded without source documents"},
            {"metric": "practices accepting a two-week status-only rehearsal", "operator": ">=", "threshold": "2/3", "evidence_required": "written opt-in and rehearsal log"},
            {"metric": "participants naming a paid alternative or explicit budget", "operator": ">=", "threshold": "1/5", "evidence_required": "direct interview statement with tool or budget reference"},
        ],
        "fail_criteria": [
            {"metric": "interviews confirming monthly recurrence", "operator": "<", "threshold": "3/5", "evidence_required": "complete interview tally"},
            {"metric": "practices accepting a status-only rehearsal", "operator": "<", "threshold": "2/3", "evidence_required": "opt-in or refusal log"},
        ],
        "stop_conditions": [
            {"condition": "a participant requires original financial or identity documents to be stored", "operator": "==", "threshold": "true", "action": "stop the rehearsal and delete any transient copy"},
            {"condition": "the workflow requires accounting advice or regulated interpretation", "operator": "==", "threshold": "true", "action": "stop and do not extend the product scope"},
        ],
        "distribution_channels": [
            {"channel": "professional bookkeeping communities", "mode": "public opt-in call for participants", "permission_basis": "moderator and participant permission required", "reddit_outreach": "no unsolicited Reddit messages"},
            {"channel": "bookkeeping operator referrals", "mode": "consented referral", "permission_basis": "participant opt-in required", "reddit_outreach": "not used"},
        ],
        "compliance": [
            "Do not store client documents, financial account numbers, identity data, or document contents.",
            "Do not provide accounting, tax, or other regulated professional advice.",
            "Use only public or consented opt-in recruitment; do not scrape or privately message Reddit users without permission.",
        ],
        "willingness_to_pay_boundary": "Only a direct interview statement, explicit commitment to a trial, existing paid substitute, budget, or payment behavior counts as willingness-to-pay evidence; Reddit score, comments, and heat do not.",
        "next_step": "Prepare the consented interview script and recruit only opt-in bookkeeping operators; do not contact Reddit users without permission.",
    }


def _freelance_profile() -> dict[str, Any]:
    return {
        "suspected_buyer": "Independent freelancer, consultant, or small agency owner responsible for invoices and payment follow-up.",
        "core_pain": "Late invoices and payment reminders require repeated manual tracking across projects, clients, and finance tools.",
        "current_workaround": "Spreadsheets, calendar reminders, invoice tools, email, and manual payment follow-up.",
        "alternatives": ["Spreadsheet and email process", "Generic invoicing or accounting software"],
        "unmet_need": "A narrow invoice-status and reminder workflow that keeps payment follow-up visible without automating collection or giving legal advice.",
        "mvp_hypothesis": "A two-week concierge reminder rehearsal can test whether freelancers value a focused invoice-status workflow before any payment integration.",
        "risks": [
            "Generic invoicing tools already compete for this workflow.",
            "Payment and collection language can cross legal or contractual boundaries.",
            "Payment-platform permissions and data handling may constrain integrations.",
        ],
        "validation_questions": [
            "How often do overdue invoices require follow-up in a typical month?",
            "Which invoice-status fields and reminder steps are tracked manually today?",
            "Would the participant try a two-week reminder rehearsal without automatic payment collection?",
            "Which invoicing tool is already paid for, and what gap remains?",
        ],
        "experiment": {
            "type": "problem interviews plus opt-in landing-page or concierge reminder rehearsal",
            "hypothesis": "Freelancers and small agencies will confirm recurring late-invoice follow-up and opt into a narrow reminder workflow without automatic collection.",
            "audience": "Independent freelancers, consultants, and small agency owners who own invoice follow-up.",
            "recruitment_channel": ["Opt-in freelancer communities", "referrals from independent consultants"],
            "steps": [
                "Run five consented interviews about overdue frequency, reminder cadence, and current paid tools.",
                "Present a lightweight value proposition or manual reminder script to opt-in participants.",
                "Rehearse a two-week status-only concierge flow; do not connect payment accounts or send messages automatically.",
                "Record direct commitments, paid alternatives, and objections; stop at any legal or privacy boundary.",
            ],
            "timebox_days": 14,
            "sample_size": {"problem_interviews": 5, "concierge_or_landing_page_participants": 5},
            "success_metrics": ["At least 3 of 5 interviews confirm monthly overdue follow-up.", "At least 2 participants accept a two-week opt-in rehearsal."],
            "cost_time_boundary": "Two weeks and no more than 10 person-hours; no paid ads, automatic payment collection, or payment-account integration.",
            "status": "planned",
        },
        "pass_criteria": [
            {"metric": "interviewees confirming monthly overdue follow-up", "operator": ">=", "threshold": "3/5", "evidence_required": "timestamped consented interview notes"},
            {"metric": "participants willing to provide an anonymized invoice-status workflow", "operator": ">=", "threshold": "2/5", "evidence_required": "explicit opt-in without invoice documents or account credentials"},
            {"metric": "participants accepting a two-week reminder rehearsal", "operator": ">=", "threshold": "2/5", "evidence_required": "written opt-in and rehearsal log"},
            {"metric": "participants naming a paid substitute, budget, or payment commitment", "operator": ">=", "threshold": "1/5", "evidence_required": "direct statement or payment behavior, not Reddit popularity"},
        ],
        "fail_criteria": [
            {"metric": "interviews confirming monthly overdue follow-up", "operator": "<", "threshold": "3/5", "evidence_required": "complete interview tally"},
            {"metric": "participants accepting a two-week reminder rehearsal", "operator": "<", "threshold": "2/5", "evidence_required": "opt-in or refusal log"},
        ],
        "stop_conditions": [
            {"condition": "the proposed flow would automatically debit, threaten, or pursue a payment", "operator": "==", "threshold": "true", "action": "stop and remove that behavior from scope"},
            {"condition": "a participant requests payment credentials or sensitive invoice documents to be stored", "operator": "==", "threshold": "true", "action": "stop the rehearsal and retain no such data"},
        ],
        "distribution_channels": [
            {"channel": "freelancer and independent-consultant communities", "mode": "public opt-in call for participants", "permission_basis": "moderator and participant permission required", "reddit_outreach": "no unsolicited Reddit messages"},
            {"channel": "consultant referrals and opt-in newsletter placements", "mode": "consented referral", "permission_basis": "participant opt-in required", "reddit_outreach": "not used"},
        ],
        "compliance": [
            "Do not automate collection, threaten non-payment consequences, or present legal or debt-collection advice.",
            "Do not connect payment accounts, store payment credentials, or ingest invoice documents in this planned rehearsal.",
            "Use only public or consented opt-in recruitment; do not scrape or privately message Reddit users without permission.",
        ],
        "willingness_to_pay_boundary": "Only a direct interview statement, explicit commitment to a trial, existing paid substitute, budget, or payment behavior counts as willingness-to-pay evidence; Reddit score, comments, and heat do not.",
        "next_step": "Prepare the consented interview script and a non-automated reminder concept; recruit only opt-in participants and do not contact Reddit users without permission.",
    }


def _generic_profile(workflow: str, target_user: str, buyer: str) -> dict[str, Any]:
    workflow_label = workflow.replace("_", " ")
    return {
        "suspected_buyer": buyer,
        "core_pain": f"The {workflow_label} workflow repeats and requires manual coordination.",
        "current_workaround": "Spreadsheets, email, reminders, and existing workflow tools.",
        "alternatives": ["Current manual process", "Existing workflow software"],
        "unmet_need": f"A narrow {workflow_label} workflow with visible status and a controlled handoff.",
        "mvp_hypothesis": f"A planned two-week opt-in rehearsal can test a narrow {workflow_label} workflow before implementation.",
        "risks": ["Existing software may already serve the workflow.", "The workflow may contain sensitive user data."],
        "validation_questions": [
            f"How often does {workflow_label} occur for this user?",
            "What is the current workaround and what fails?",
            "Would the user opt into a two-week manual rehearsal?",
        ],
        "experiment": {
            "type": "problem interviews plus opt-in concierge rehearsal",
            "hypothesis": f"{target_user} will confirm repeated {workflow_label} pain and opt into a narrow rehearsal.",
            "audience": target_user,
            "recruitment_channel": ["Public opt-in professional communities", "consented referrals"],
            "steps": ["Run five consented interviews.", "Invite opt-in participants to a two-week manual rehearsal.", "Record quantitative outcomes without storing sensitive source data."],
            "timebox_days": 14,
            "sample_size": {"problem_interviews": 5, "rehearsal_participants": 3},
            "success_metrics": ["At least 3 of 5 interviews confirm recurrence.", "At least 2 of 3 participants opt in."],
            "cost_time_boundary": "Two weeks and no more than 10 person-hours; no paid acquisition or sensitive-data storage.",
            "status": "planned",
        },
        "pass_criteria": [
            {"metric": "interviewees confirming recurrence", "operator": ">=", "threshold": "3/5", "evidence_required": "consented interview tally"},
            {"metric": "participants accepting rehearsal", "operator": ">=", "threshold": "2/3", "evidence_required": "opt-in log"},
            {"metric": "participants naming a paid alternative or budget", "operator": ">=", "threshold": "1/5", "evidence_required": "direct statement or payment behavior"},
        ],
        "fail_criteria": [
            {"metric": "interviewees confirming recurrence", "operator": "<", "threshold": "3/5", "evidence_required": "interview tally"},
            {"metric": "participants accepting rehearsal", "operator": "<", "threshold": "2/3", "evidence_required": "opt-in log"},
        ],
        "stop_conditions": [
            {"condition": "sensitive source data is required for the rehearsal", "operator": "==", "threshold": "true", "action": "stop and narrow the scope"},
            {"condition": "unapproved platform access is required", "operator": "==", "threshold": "true", "action": "stop and do not automate"},
        ],
        "distribution_channels": [
            {"channel": "professional communities", "mode": "public opt-in call", "permission_basis": "moderator and participant permission required", "reddit_outreach": "no unsolicited Reddit messages"},
        ],
        "compliance": [
            "Use opt-in participants and retain only short structured notes.",
            "Do not store sensitive source content or provide regulated advice.",
            "Do not scrape or privately message Reddit users without permission.",
        ],
        "willingness_to_pay_boundary": "Only direct interviews, explicit commitments, paid substitutes, budgets, or payment behavior count as willingness-to-pay evidence; Reddit score and heat do not.",
        "next_step": "Prepare the consented interview script and recruit opt-in participants; do not contact Reddit users without permission.",
    }


def _validate_pack(
    pack: ValidationPack,
    card: dict[str, Any],
    decision: dict[str, Any],
    expected_batch_id: str,
) -> list[str]:
    errors: list[str] = []
    prefix = f"pack {pack.card_id}"
    required_text = (
        "pack_id", "card_id", "cluster_id", "review_action", "reviewed_at", "batch_id",
        "direction_title", "target_user", "suspected_buyer", "repeated_workflow", "core_pain",
        "current_workaround", "unmet_need", "mvp_hypothesis", "next_step",
        "willingness_to_pay_boundary",
    )
    for field in required_text:
        if not _text(getattr(pack, field)):
            errors.append(f"{prefix}: missing {field}")
    forbidden = _forbidden_text(pack.to_dict())
    if forbidden:
        errors.append(f"{prefix}: placeholder/TBD/unknown marker found in {forbidden}")
    if pack.pack_id != f"pack-{pack.card_id}":
        errors.append(f"{prefix}: pack_id is not stable for card_id")
    if pack.card_id != _text(card.get("card_id")):
        errors.append(f"{prefix}: card_id mismatch")
    if pack.cluster_id != _text(card.get("cluster_id")) or pack.cluster_id != _text(decision.get("cluster_id")):
        errors.append(f"{prefix}: cluster_id does not match card and review decision")
    if pack.review_action != _text(decision.get("action")):
        errors.append(f"{prefix}: review_action does not match review decision")
    if pack.reviewed_at != _text(decision.get("reviewed_at")) or not _timezone_aware(pack.reviewed_at):
        errors.append(f"{prefix}: reviewed_at must match review decision and include timezone")
    if expected_batch_id and pack.batch_id != expected_batch_id:
        errors.append(f"{prefix}: batch_id does not match review batch")
    if pack.status != "planned":
        errors.append(f"{prefix}: status must be planned")

    errors.extend(_validate_evidence(pack, card, prefix))
    if len(pack.counterevidence_and_risks) < 2:
        errors.append(f"{prefix}: counterevidence_and_risks requires at least 2 items")
    else:
        for index, item in enumerate(pack.counterevidence_and_risks, 1):
            if not isinstance(item, dict) or not _text(item.get("risk")):
                errors.append(f"{prefix}: counterevidence item {index} is incomplete")
            elif not (_text(item.get("source_ref")) or _text(item.get("uncertainty"))):
                errors.append(f"{prefix}: counterevidence item {index} requires source_ref or uncertainty")
    if len(pack.validation_questions) < 3 or not all(_text(item) for item in pack.validation_questions):
        errors.append(f"{prefix}: validation_questions requires at least 3 non-empty questions")
    errors.extend(_validate_experiment(pack.experiment, prefix))
    errors.extend(_validate_metrics(pack.pass_criteria, prefix, "pass_criteria", minimum=3))
    errors.extend(_validate_metrics(pack.fail_criteria, prefix, "fail_criteria", minimum=2))
    errors.extend(_validate_stop_conditions(pack.stop_conditions, prefix))
    if not pack.distribution_channels:
        errors.append(f"{prefix}: distribution_channels is required")
    for index, item in enumerate(pack.distribution_channels, 1):
        if not isinstance(item, dict) or not all(_text(item.get(field)) for field in ("channel", "mode", "permission_basis")):
            errors.append(f"{prefix}: distribution channel {index} requires channel, mode, and permission_basis")
        if "automated outreach" in _flatten_text(item).lower() or "without permission" in _flatten_text(item).lower():
            errors.append(f"{prefix}: distribution channel {index} permits unauthorized outreach")
    if not pack.compliance_and_platform_dependencies or not all(_text(item) for item in pack.compliance_and_platform_dependencies):
        errors.append(f"{prefix}: compliance_and_platform_dependencies is required")
    payment_boundary = pack.willingness_to_pay_boundary.lower()
    if not ("direct" in payment_boundary and ("interview" in payment_boundary or "commitment" in payment_boundary)):
        errors.append(f"{prefix}: willingness-to-pay boundary must require direct evidence")
    if not ("score" in payment_boundary or "heat" in payment_boundary) or "not" not in payment_boundary:
        errors.append(f"{prefix}: willingness-to-pay boundary must exclude Reddit popularity")
    trace = pack.traceability
    if not isinstance(trace, dict) or not all(_text(trace.get(field)) for field in ("card_id", "cluster_id", "source_batch_id")):
        errors.append(f"{prefix}: traceability requires card, cluster, and source batch identifiers")
    if any(marker in _flatten_text(trace).lower() for marker in ("/users/", "/home/", "token")):
        errors.append(f"{prefix}: traceability contains a private path or token reference")
    return errors


def _validate_evidence(pack: ValidationPack, card: dict[str, Any], prefix: str) -> list[str]:
    errors: list[str] = []
    if not 3 <= len(pack.evidence) <= 5:
        errors.append(f"{prefix}: evidence must contain 3-5 items")
    card_urls: set[str] = set()
    for item in card.get("evidence", []):
        try:
            canonical = canonicalize_reddit_url(_text(item.get("url")))
        except ValueError:
            continue
        if is_reddit_thread_url(canonical):
            card_urls.add(canonical)
    pack_urls: list[str] = []
    for index, item in enumerate(pack.evidence, 1):
        if not isinstance(item, dict):
            errors.append(f"{prefix}: evidence item {index} is not an object")
            continue
        try:
            canonical = canonicalize_reddit_url(_text(item.get("url")))
        except ValueError:
            errors.append(f"{prefix}: evidence item {index} has invalid Reddit URL")
            continue
        if not is_reddit_thread_url(canonical):
            errors.append(f"{prefix}: evidence item {index} is not a Reddit thread URL")
        pack_urls.append(canonical)
        required = ("subreddit", "short_summary", "signal_contribution", "channel", "batch_id", "access_status", "review_status", "why_selected")
        if not all(_text(item.get(field)) for field in required):
            errors.append(f"{prefix}: evidence item {index} lacks required provenance or why_selected")
        if not (_text(item.get("original_query")) or _text(item.get("discovery_method"))):
            errors.append(f"{prefix}: evidence item {index} requires original_query or discovery_method")
        if len(_text(item.get("short_summary"))) > 500:
            errors.append(f"{prefix}: evidence item {index} summary is too long")
    if len(pack_urls) != len(set(pack_urls)):
        errors.append(f"{prefix}: evidence URLs must be unique")
    if set(pack_urls) - card_urls:
        errors.append(f"{prefix}: evidence URL is not from the card evidence")
    return errors


def _validate_experiment(experiment: dict[str, Any], prefix: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(experiment, dict):
        return [f"{prefix}: experiment is required"]
    required = ("type", "hypothesis", "audience", "recruitment_channel", "steps", "timebox_days", "sample_size", "success_metrics", "cost_time_boundary")
    for field in required:
        if not experiment.get(field):
            errors.append(f"{prefix}: experiment missing {field}")
    if experiment.get("status") not in {None, "planned"}:
        errors.append(f"{prefix}: experiment must be planned, not completed")
    if not isinstance(experiment.get("timebox_days"), int) or experiment.get("timebox_days", 0) <= 0:
        errors.append(f"{prefix}: experiment timebox_days must be a positive integer")
    if not isinstance(experiment.get("success_metrics"), list) or len(experiment.get("success_metrics", [])) < 2:
        errors.append(f"{prefix}: experiment needs at least 2 success metrics")
    completed = [marker for marker in COMPLETED_EXPERIMENT_MARKERS if marker in _flatten_text(experiment).lower()]
    if completed:
        errors.append(f"{prefix}: experiment contains completed claim(s): {completed}")
    return errors


def _validate_metrics(items: tuple[dict[str, Any], ...], prefix: str, name: str, minimum: int) -> list[str]:
    errors: list[str] = []
    if len(items) < minimum:
        errors.append(f"{prefix}: {name} requires at least {minimum} items")
        return errors
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict) or not all(_text(item.get(field)) for field in ("metric", "operator", "threshold", "evidence_required")):
            errors.append(f"{prefix}: {name} item {index} requires metric/operator/threshold/evidence_required")
        elif not re.search(r"\d", _text(item.get("threshold"))):
            errors.append(f"{prefix}: {name} item {index} threshold must be quantifiable")
    return errors


def _validate_stop_conditions(items: tuple[dict[str, Any], ...], prefix: str) -> list[str]:
    errors: list[str] = []
    if len(items) < 2:
        errors.append(f"{prefix}: stop_conditions requires at least 2 items")
        return errors
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict) or not all(_text(item.get(field)) for field in ("condition", "operator", "threshold", "action")):
            errors.append(f"{prefix}: stop condition {index} requires condition/operator/threshold/action")
    return errors


def _select_evidence(items: Any, workflow: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    ranked = sorted(
        (item for item in items if isinstance(item, dict)),
        key=lambda item: (-_signal_total(item.get("signal_contribution")), _text(item.get("url"))),
    )
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in ranked:
        try:
            url = canonicalize_reddit_url(_text(item.get("url")))
        except ValueError:
            url = _text(item.get("url"))
        if url in seen:
            continue
        seen.add(url)
        selected.append(
            {
                "url": url,
                "subreddit": _text(item.get("subreddit")),
                "short_summary": _text(item.get("candidate_summary") or item.get("short_summary") or item.get("text")),
                "signal_contribution": item.get("signal_contribution", {}),
                "channel": _text(item.get("channel") or item.get("source")),
                "original_query": _text(item.get("original_query")),
                "discovery_method": _text(item.get("discovery_method")),
                "batch_id": _text(item.get("batch_id")),
                "access_status": _text(item.get("access_status")),
                "review_status": _text(item.get("review_status")),
                "why_selected": f"Selected as a high-signal independent example of the {workflow.replace('_', ' ')} workflow.",
            }
        )
        if len(selected) == 5:
            break
    return selected


def _signal_total(value: Any) -> int:
    if not isinstance(value, dict):
        return 0
    total = value.get("total")
    return total if isinstance(total, int) else 0


def _card_batch_id(card: dict[str, Any]) -> str:
    values = {
        _text(item.get("batch_id"))
        for item in card.get("evidence", [])
        if isinstance(item, dict) and _text(item.get("batch_id"))
    }
    if _text(card.get("batch_id")):
        values.add(_text(card.get("batch_id")))
    return next(iter(values)) if len(values) == 1 else ""


def _decision_rows(value: list[dict[str, Any]] | dict[str, Any]) -> list[dict[str, Any]]:
    rows = value.get("decisions", []) if isinstance(value, dict) else value
    return rows if isinstance(rows, list) else []


def _render_index(pack_set: PackSet, gate: GateResult) -> str:
    lines = [
        "# Planned Validation Packs",
        "",
        f"- Batch: `{pack_set.batch_id}`",
        f"- Gate passed: `{str(gate.passed).lower()}`",
        f"- Pack count: `{len(pack_set.packs)}`",
        "",
        "These are planned experiments only. No interviews, landing page, concierge rehearsal, or payment test has been executed.",
        "",
        "## Selected directions",
        "",
    ]
    for pack in sorted(pack_set.packs, key=lambda item: item.card_id):
        lines.append(f"- [{pack.card_id}]({pack.card_id}.md) — {pack.direction_title} (`{pack.review_action}`)")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in pack_set.limitations)
    return "\n".join(lines) + "\n"


def _render_metric(item: dict[str, Any]) -> str:
    return f"- {item.get('metric') or item.get('condition')}: {item.get('operator')} {item.get('threshold')}; evidence: {item.get('evidence_required') or item.get('action')}"


def _timezone_aware(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _forbidden_text(value: Any) -> str:
    lowered = _flatten_text(value).lower()
    for marker in FORBIDDEN_MARKERS:
        if marker in lowered:
            return marker
    return ""


def _flatten_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(f"{_flatten_text(key)} {_flatten_text(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_flatten_text(item) for item in value)
    return str(value) if value is not None else ""


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [_text(item) for item in value if _text(item)]


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""
