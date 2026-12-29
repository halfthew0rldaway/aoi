"""Pure stateless understanding, planning, observation, and dialogue helpers for ConversationCoordinator.

All classes (`ConversationInterpreter`, `TaskPlanner`, `ExecutionObserver`, `DialogueManager`)
are strictly stateless (`@staticmethod` / `@classmethod`) and own zero mutable coordinator state.
`ConversationCoordinator` remains the sole authoritative orchestrator.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from app_context import APP_CAPABILITY_REGISTRY
from slot_filling import spotify_media_matches_query
from conversation_models import (
    APPROVAL_REQUIRED_RISKS,
    BROWSER_CAPABILITIES,
    MUTATING_RISKS,
    TERMINAL_STEP_STATUSES,
    TERMINAL_TASK_STATUSES,
    ConversationState,
    InterpretedUtterance,
    PlanStep,
    ResponseCategory,
    RiskClass,
    StepStatus,
    TaskPlan,
    TaskStatus,
    TurnKind,
    _json_dumps,
    _now_ms,
)
from language_policy import sanitize_spoken_response
from speech_composer import ConversationSpeechComposer
from voice_policy import ResponseLengthPolicyEngine


_WAKE_PREFIX_RE = re.compile(r"^\s*(?:hey\s+friday|ok\s+friday|friday)[,.\s]+", re.IGNORECASE)
_NO_MODIFY_RE = re.compile(
    r"\b(?:don'?t|do\s+not|stop\s+before\s+you)\s+(?:change|modify|fix|touch|kill|close|restart|alter|edit|apply)\b|"
    r"\bjust\s+(?:show|tell)\s+me\s+(?:what\s+you\s+found|the\s+results?|your\s+findings?)\b|"
    r"\bno\s+(?:changes|modifications)\s+yet\b",
    re.IGNORECASE,
)
_INTERIM_QUESTION_RE = re.compile(
    r"\b(?:what'?s|what\s+is)\s+the\s+(?:most\s+likely\s+)?(?:cause|issue|problem|status|finding)\s*(?:so\s+far)?\b|"
    r"\bwhat\s+(?:have\s+you|did\s+you)\s+(?:found|find|seen|see)\s*(?:so\s+far|yet)?\b|"
    r"\b(?:any|what)\s+findings?\s*(?:so\s+far|yet)?\b|"
    r"\bhow'?s\s+(?:that|it|the\s+(?:check|scan|investigation))\s+going\b|"
    r"\bstatus\s*(?:so\s+far|update)?\??$",
    re.IGNORECASE,
)
_ADDITION_RE = re.compile(
    r"^\s*(?:and\s+)?(?:also|oh\s+also|please\s+also|could\s+you\s+also|can\s+you\s+also|include|add|check\s+.*?\s+too\b|plus\b)",
    re.IGNORECASE,
)
_PRIORITY_CHANGE_RE = re.compile(
    r"\b(?:prioriti[sz]e|put\s+.*\s+first|focus\s+on\s+.*\s+first|(?:check|do|run)\s+.{2,40}\s+first)\b",
    re.IGNORECASE,
)
_CANCEL_TASK_RE = re.compile(
    r"^\s*(?:(?:actually|hold\s+on|wait)[,.\s]+)?(?:(?:cancel(?:\s+(?:that|it|the\s+task|everything))?|stop\s+(?:what\s+you'?re\s+doing|the\s+task|that|it|everything)|abort|never\s*mind(?:\s*[,.\s]*cancel(?:\s+that)?)?|forget\s+it|drop\s+(?:that|the\s+task))\b|stop\s*[.!?]*$)",
    re.IGNORECASE,
)
_APPROVE_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|sure|go\s+ahead|approve|approved|do\s+it|proceed|confirm|confirmed|ok(?:ay)?|ya|lanjut)\s*[.!?]*$",
    re.IGNORECASE,
)
_DENY_RE = re.compile(
    r"^\s*(?:no|nope|nah|deny|reject|don'?t|do\s+not|cancel|skip\s+that|batal|jangan)\s*[.!?]*$",
    re.IGNORECASE,
)
_RESUME_RE = re.compile(
    r"^\s*(?:please\s+|okay[,.\s]+|alright[,.\s]+)?(?:continue|keep\s+going|resume)\s*[.!?]*$|"
    r"\b(?:continue|pick\s+up|resume)\s+(?:where\s+we\s+left\s+off|what\s+we\s+were\s+(?:doing|working\s+on)(?:\s+(?:yesterday|earlier|last\s+time))?|the\s+(?:previous|last)\s+(?:task|investigation|check|workflow))\b",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"^\s*(?:wait|no|actually|sorry|hold\s+on)[,.\s]+(?:(?:what\s+about|check|use|open|switch\s+to|focus\s+on|instead|not)\b.*)",
    re.IGNORECASE,
)
_ORDINAL_OPTION_RE = re.compile(
    r"\b(?:the\s+)?(first|second|third|last|previous|other)\s+(?:option|one|choice|result|item)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_VAGUE_RE = re.compile(
    r"^\s*(?:find|pick|choose|open|run|check|show|use|do|fix|delete)\s+(?:the\s+best\s+one|that\s+one|that|this\s+one|this|it|them)\s*[.!?]*$",
    re.IGNORECASE,
)
_PC_SLOW_RE = re.compile(
    r"\b(?:pc|computer|laptop|system|machine|windows)\b.*\b(?:slow(?:ly|ing|down|ness)?|sluggish|lag|laggy|lagging|freezing|heavy|high\s+(?:cpu|ram|memory|disk))\b|"
    r"\b(?:why\s+is\s+my\s+(?:pc|computer|system)\s+(?:running\s+)?slow(?:ly)?)\b|"
    r"\b(?:check|inspect|diagnose)\s+(?:my\s+)?(?:cpu|ram|memory|disk|startup|background\s+process)",
    re.IGNORECASE,
)
_NET_DIAG_RE = re.compile(
    r"(?:\b(?:dns|router|gateway|packet\s+loss|latency|ping|wi-fi|wifi)\b|"
    r"\b(?:network|internet|connection)\b.*\b(?:slow|lag|laggy|dropping|dropped|unstable|disconnect(?:ing|ed)?|outage|down|issue|problem|check|diagnose|status|test|fix|broken|bad|weak|why)\b|"
    r"\b(?:check|diagnose|test|fix|why\s+is)\b.*\b(?:network|internet|connection)\b)",
    re.IGNORECASE,
)
_SIMPLE_OPEN_RE = re.compile(
    r"^\s*(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|switch\s+to|focus)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,40}?)(?:\s+(?:please|now|for\s+me))?\s*[.!?]*$",
    re.IGNORECASE,
)
_SIMPLE_VOLUME_RE = re.compile(
    r"\b(?:set\s+volume\s+to\s+(\d{1,3})|volume\s+(up|down)|(mute|unmute)(?:\s+(?:the\s+)?(?:audio|sound|volume))?)\b",
    re.IGNORECASE,
)
_CASUAL_RE = re.compile(
    r"^\s*(?:(?:hey|hi|hello)\s+friday[,.\s!?]*)?(?:hi|hello|hey|yo|sup|(?:good\s+)?(?:morning|afternoon|evening)(?:\s+friday)?|thanks|thank\s+you|cheers|"
    r"how(?:'s|\s+is)\s+it\s+going|how\s+are\s+you(?:\s+doing)?|what(?:'s|\s+is)\s+up|you\s+there|you\s+good|testing)\s*[.!?]*$",
    re.IGNORECASE,
)
_REFLECTIVE_OR_OPINION_CHAT_RE = re.compile(
    r"(?:\b(?:what\s+do\s+you\s+think|do\s+you\s+think|how\s+do\s+you\s+feel\s+about|your\s+(?:take|opinion|thoughts?)\s+on|"
    r"i'?m\s+(?:so\s+|really\s+|pretty\s+)?(?:tired|exhausted|stressed|burned\s+out|bored|overwhelmed|excited|happy|frustrated)|"
    r"had\s+a\s+(?:long|rough|tough|crazy|weird|good|great)\s+day|"
    r"you\s+know\s+what\s+happened|guess\s+what|let'?s\s+(?:talk|chat)(?:\s+about)?|"
    r"just\s+wanted\s+to\s+(?:talk|chat|vent)|tell\s+me\s+what\s+you\s+think)\b)",
    re.IGNORECASE,
)

_KNOWN_PROCESS_TARGETS = (
    ("chrome", "Google Chrome"),
    ("firefox", "Mozilla Firefox"),
    ("edge", "Microsoft Edge"),
    ("discord", "Discord"),
    ("spotify", "Spotify"),
    ("code", "Visual Studio Code"),
    ("vs code", "Visual Studio Code"),
    ("steam", "Steam"),
    ("dota", "Dota 2"),
    ("valorant", "VALORANT"),
    ("obs", "OBS Studio"),
    ("docker", "Docker"),
    ("python", "Python"),
    ("node", "Node.js"),
)


def _extract_process_target(text: str) -> tuple[str, str] | None:
    low = text.lower()
    for needle, label in _KNOWN_PROCESS_TARGETS:
        if re.search(rf"\b{re.escape(needle)}\b", low):
            return needle, label
    m = re.search(
        r"\b(?:whether|if|check)\s+([a-zA-Z][a-zA-Z0-9_-]{1,24})\s+(?:is\s+)?(?:consuming|using|eating|taking|hogging)\b",
        text,
        re.IGNORECASE,
    )
    if m:
        raw = m.group(1).strip()
        if raw.lower() not in {"my", "the", "it", "this", "that", "something", "anything", "router"}:
            return raw.lower(), raw
    return None


def _infer_known_app_label(text: str) -> str | None:
    low = (text or "").lower()
    for needle, label in _KNOWN_PROCESS_TARGETS:
        if re.search(rf"\b{re.escape(needle)}\b", low):
            return label
    if re.search(r"\b(?:microsoft\s+)?word\b", low):
        return "Microsoft Word"
    return None


class ConversationInterpreter:
    """Stream B: Classifies utterances relative to authoritative conversation & task state."""

    @staticmethod
    def strip_wake_phrase(raw: str) -> str:
        cleaned = _WAKE_PREFIX_RE.sub("", (raw or "").strip()).strip()
        return cleaned or (raw or "").strip()

    @staticmethod
    def normalize_repeated_command(text: str) -> str:
        """Normalize punctuated ASR prefixes like 'Spotify. Open Spotify.' or 'Spotify — open it.'."""
        clean = " ".join((text or "").strip().split())
        # Leading filler/ack clause ("Okay. Open Spotify.", "Hey, open Word.")
        clean = re.sub(r"^(?:okay|ok|hey|alright|well|um|uh)[,.\s—–-]+\s*(?=(?:open|launch|start|switch|focus|play|pause|stop|find|search|close|mute|unmute)\b)", "", clean, flags=re.IGNORECASE)
        # Repeated leading app noun ("Spotify. Open Spotify." -> "Open Spotify.")
        m_rep = re.match(
            r"^([a-zA-Z0-9 ]{2,24}?)\s*[.,:;!—–-]+\s+(?:(?:could|can|would)\s+you\s+|please\s+)?(open|launch|start|switch\s+to|focus)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,32})[.!?]*$",
            clean,
            re.IGNORECASE,
        )
        if m_rep:
            lead = m_rep.group(1).strip().lower()
            verb = m_rep.group(2).strip()
            target = m_rep.group(3).strip().rstrip(".!? ")
            if target.lower() in {"it", "that", "this", lead} or lead in target.lower() or target.lower() in lead:
                resolved_target = m_rep.group(1).strip() if target.lower() in {"it", "that", "this"} else target
                return f"{verb} {resolved_target}."
        return clean

    @classmethod
    def interpret(cls, raw_transcript: str, state: ConversationState) -> InterpretedUtterance:
        raw = (raw_transcript or "").strip()
        clean = cls.normalize_repeated_command(cls.strip_wake_phrase(raw))
        low = clean.lower()
        active_task = state.active_task()
        has_live_task = active_task is not None and active_task.status not in TERMINAL_TASK_STATUSES
        awaiting_approval_steps = (
            [s for s in active_task.steps if s.status == "awaiting_approval"]
            if active_task
            else []
        )

        # 1. Explicit approval / rejection when a step is awaiting approval
        if awaiting_approval_steps:
            if _APPROVE_RE.match(clean):
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent=f"approve:{awaiting_approval_steps[0].step_id}",
                    turn_kind="approval_grant",
                    domain=active_task.domain if active_task else "general",
                    entities={"step_id": awaiting_approval_steps[0].step_id},
                )
            if _DENY_RE.match(clean):
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent=f"deny:{awaiting_approval_steps[0].step_id}",
                    turn_kind="approval_deny",
                    domain=active_task.domain if active_task else "general",
                    entities={"step_id": awaiting_approval_steps[0].step_id},
                )

        # 2. Answering a pending clarification question
        if state.pending_question is not None and not _CANCEL_TASK_RE.match(clean):
            resolved_ref: dict[str, str] = {"pending_question_id": state.pending_question.question_id}
            ord_m = _ORDINAL_OPTION_RE.search(clean)
            chosen_opt: str | None = None
            if ord_m and state.pending_question.options:
                lbl = ord_m.group(1).lower()
                if lbl == "other":
                    alts = [o for o in state.pending_question.options if o != state.last_chosen_option]
                    chosen_opt = alts[0] if alts else state.pending_question.options[-1]
                else:
                    idx_map = {"first": 0, "second": 1, "third": 2, "last": -1, "previous": -1}
                    idx = idx_map.get(lbl)
                    if idx is not None and abs(idx) <= len(state.pending_question.options):
                        chosen_opt = state.pending_question.options[idx]
                if chosen_opt:
                    resolved_ref["selected_option"] = chosen_opt
            elif re.match(r"^\s*(?:this\s+one|that\s+one)\s*[.!?]*$", clean, re.I) and state.pending_question.options:
                chosen_opt = state.pending_question.options[0]
                resolved_ref["selected_option"] = chosen_opt
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"clarification_answer:{chosen_opt or clean}",
                turn_kind="clarification_answer",
                entities={"answer": chosen_opt or clean, "original_utterance": state.pending_question.original_utterance},
                resolved_references=resolved_ref,
            )

        # 3. Constraint: "Don't change anything yet. Just tell me what you found."
        if _NO_MODIFY_RE.search(clean) and (active_task is not None):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="constrain_read_only_and_report",
                turn_kind="constraint_no_modify",
                domain=active_task.domain,
                entities={"no_modify": True, "report_findings": True},
            )

        # 4. Interim progress / causal question while task is running or recently completed
        if _INTERIM_QUESTION_RE.search(clean) and active_task is not None:
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="query_current_findings",
                turn_kind="interim_question",
                domain=active_task.domain,
                resolved_references={"task_id": active_task.task_id},
            )

        # 4b. Priority change mid-task ("Check Chrome first", "Prioritize DNS first")
        if has_live_task and active_task is not None and _PRIORITY_CHANGE_RE.search(clean):
            proc_target = _extract_process_target(clean)
            entities_p: dict[str, Any] = {"priority_text": clean}
            if proc_target:
                entities_p["process_query"] = proc_target[0]
                entities_p["process_label"] = proc_target[1]
                entities_p["target_capability"] = "local.diag.process_group"
            elif re.search(r"\bdns\b", low):
                entities_p["target_capability"] = "local.diag.dns_check"
            elif re.search(r"\bpacket\s+loss\b", low):
                entities_p["target_capability"] = "local.diag.packet_loss"
            elif re.search(r"\b(?:router|gateway)\b", low):
                entities_p["target_capability"] = "local.diag.router_check"
            elif re.search(r"\bdisk\b", low):
                entities_p["target_capability"] = "local.diag.disk"
            elif re.search(r"\bstartup\b", low):
                entities_p["target_capability"] = "local.diag.startup_apps"
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"change_priority:{entities_p.get('target_capability') or clean[:48]}",
                turn_kind="priority_change",
                domain=active_task.domain,
                entities=entities_p,
                resolved_references={"task_id": active_task.task_id},
            )

        # 5. Mid-task addition ("Also check whether Chrome is consuming too much memory", "Also check packet loss")
        # Only fold into the active task when it is a diagnostic investigation! If the user has an unrelated
        # app/media task (e.g. Spotify open) and says "Also check my network status", let it run as an
        # independent concurrent task below.
        if active_task is not None and active_task.domain in {"pc_diagnostics", "network_diagnostics"} and (
            _ADDITION_RE.search(clean)
            or (has_live_task and re.search(r"\b(?:too|as\s+well)\s*[.!?]*$", low))
        ):
            proc_target = _extract_process_target(clean)
            entities: dict[str, Any] = {"addition_text": clean}
            if proc_target:
                entities["process_query"] = proc_target[0]
                entities["process_label"] = proc_target[1]
            if re.search(r"\bpacket\s+loss\b", low):
                entities["add_capability"] = "local.diag.packet_loss"
            elif re.search(r"\b(?:router|gateway)\b", low):
                entities["add_capability"] = "local.diag.router_check"
            elif re.search(r"\bdns\b", low):
                entities["add_capability"] = "local.diag.dns_check"
            elif re.search(r"\bstartup\b", low):
                entities["add_capability"] = "local.diag.startup_apps"
            elif re.search(r"\bdisk|storage\b", low):
                entities["add_capability"] = "local.diag.disk"
            elif proc_target:
                entities["add_capability"] = "local.diag.process_group"
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"add_to_task:{entities.get('add_capability') or clean[:48]}",
                turn_kind="addition_to_task",
                domain=active_task.domain,
                entities=entities,
                resolved_references={"task_id": active_task.task_id, "topic": state.active_topic},
            )

        # 6. Explicit task cancellation or "never mind" / "forget it" dismissal
        if _CANCEL_TASK_RE.match(clean):
            if has_live_task:
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent="cancel_active_task",
                    turn_kind="cancel_task",
                    domain=active_task.domain if active_task else "general",
                    resolved_references={"task_id": active_task.task_id} if active_task else {},
                )
            if state.pending_question is not None or state.slot_state.awaiting_continuation or re.match(
                r"^\s*(?:never\s*mind|forget\s+it|cancel(?:\s+that)?)\b", clean, re.I
            ):
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent="dismiss_never_mind",
                    turn_kind="cancel_task",
                    domain="general",
                )

        # 7. Resume previous task ("continue", "continue where we left off", "continue what we were doing yesterday")
        if _RESUME_RE.search(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="resume_previous_task",
                turn_kind="resume_previous",
            )

        # 8. Correction / ordinal reference ("Wait, what about the second option?", "Actually check Firefox instead")
        if _CORRECTION_RE.match(clean):
            resolved_ref = {}
            ord_m = _ORDINAL_OPTION_RE.search(clean)
            if ord_m:
                label = ord_m.group(1).lower()
                if label == "other" and state.recent_options:
                    alts = [o for o in state.recent_options if o != state.last_chosen_option]
                    resolved_ref["target_option"] = alts[0] if alts else state.recent_options[-1]
                else:
                    idx_map = {"first": 0, "second": 1, "third": 2, "last": -1, "previous": -1}
                    idx = idx_map.get(label)
                    if idx is not None and state.recent_options and abs(idx) <= len(state.recent_options):
                        resolved_ref["target_option"] = state.recent_options[idx]
                    elif active_task and active_task.steps:
                        resolved_ref["target_task"] = active_task.goal
            proc_target = _extract_process_target(clean)
            entities = {"correction_text": clean}
            if proc_target:
                entities["process_query"] = proc_target[0]
                entities["process_label"] = proc_target[1]
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"correction:{resolved_ref.get('target_option') or clean[:60]}",
                turn_kind="correction",
                domain=active_task.domain if active_task else "general",
                entities=entities,
                resolved_references=resolved_ref,
            )

        # 9. Vague reference ("Find the best one", "Open that", "This one", "The other one")
        if _AMBIGUOUS_VAGUE_RE.match(clean):
            # Resolve unambiguously when a single clear browser result exists for "Open that"!
            if re.match(r"^\s*open\s+(?:that(?:\s+one)?|this(?:\s+one)?|it)\s*[.!?]*$", clean, re.I):
                if state.workflow_context.browser_search_results:
                    top_r = state.workflow_context.browser_search_results[0]
                    return InterpretedUtterance(
                        raw_transcript=raw,
                        interpreted_intent=f"open_referenced_result:{top_r.get('title', 'result')}",
                        turn_kind="followup_question",
                        domain="browser",
                        entities={"open_result_index": 0},
                        resolved_references={"referenced_item": str(top_r.get("title") or top_r.get("url") or "top result")},
                    )
            if state.recent_options:
                prompt = f"Do you mean the best option from {', '.join(state.recent_options[:3])}?"
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent="clarify_ambiguous_reference",
                    turn_kind="clarification_needed",
                    confidence=0.45,
                    ambiguity_reason="underspecified_referent",
                    clarification_prompt=prompt,
                    clarification_options=list(state.recent_options[:4]),
                )
            if state.active_topic:
                prompt = f"Do you mean the best option for {state.active_topic}, or something else?"
            else:
                prompt = "Which item or comparison are you referring to? Give me a quick hint and I'll look into it."
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="clarify_ambiguous_reference",
                turn_kind="clarification_needed",
                confidence=0.35,
                ambiguity_reason="missing_referent",
                clarification_prompt=prompt,
            )

        # 10. Follow-up question with pronoun/ordinal reference to recent results ("the other one", "this one", "the second option")
        ord_m = _ORDINAL_OPTION_RE.search(clean)
        if ord_m and (state.recent_options or active_task is not None):
            lbl = ord_m.group(1).lower()
            if lbl == "other" and state.recent_options:
                alts = [o for o in state.recent_options if o != state.last_chosen_option]
                ref_val = alts[0] if alts else state.recent_options[-1]
            else:
                idx_map = {"first": 0, "second": 1, "third": 2, "last": -1, "previous": -1}
                idx = idx_map.get(lbl)
                ref_val = (
                    state.recent_options[idx]
                    if (idx is not None and state.recent_options and abs(idx) <= len(state.recent_options))
                    else (active_task.findings_summary[:120] if active_task and active_task.findings_summary else state.active_topic)
                )
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"followup:{clean[:60]}",
                turn_kind="followup_question",
                domain=active_task.domain if active_task else "general",
                resolved_references={"referenced_item": ref_val or "previous_result"},
            )

        # 11. Casual conversation (short check-ins/greetings/thanks vs rich reflective/opinion chat)
        if _CASUAL_RE.match(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="casual_chat",
                turn_kind="casual_conversation",
                domain="general",
            )
        if (
            _REFLECTIVE_OR_OPINION_CHAT_RE.search(clean)
            and not _SIMPLE_OPEN_RE.match(clean)
            and not _SIMPLE_VOLUME_RE.search(clean)
            and not _PC_SLOW_RE.search(clean)
            and not _NET_DIAG_RE.search(clean)
        ):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="casual_conversation_llm",
                turn_kind="casual_conversation",
                domain="general",
                entities={"needs_llm": True, "prompt": clean},
            )

        # 12. New Requests — Deterministic Fast Path vs Structured Multi-Step Planning
        if _PC_SLOW_RE.search(clean):
            proc_target = _extract_process_target(clean)
            ent: dict[str, Any] = {
                "want_startup": bool(re.search(r"\bstartup\b", low)),
                "want_disk": bool(re.search(r"\bdisk|storage|drive|slow(?:ly|down)?|sluggish\b", low)),
                "want_processes": True,
                "want_remediation": bool(re.search(r"\b(?:fix|clean|kill|close|optimize|speed\s+up)\b", low)),
                # Support multi-instruction single utterance (e.g., slow PC + router/packet loss/DNS!)
                "want_network": bool(_NET_DIAG_RE.search(clean)),
                "want_router": bool(re.search(r"\brouter|gateway\b", low)),
                "want_packet_loss": bool(re.search(r"\bpacket\s+loss|drop|dropping\b", low)),
                "want_dns": bool(re.search(r"\bdns\b", low)),
            }
            if proc_target:
                ent["process_query"] = proc_target[0]
                ent["process_label"] = proc_target[1]
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="investigate_pc_performance",
                turn_kind="new_request",
                domain="pc_diagnostics",
                entities=ent,
            )

        if _NET_DIAG_RE.search(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="investigate_network_health",
                turn_kind="new_request",
                domain="network_diagnostics",
                entities={
                    "want_dns": bool(re.search(r"\bdns|unstable|network|internet|slow\b", low)),
                    "want_router": bool(re.search(r"\brouter|gateway|wifi|wi-fi\b", low)),
                    "want_packet_loss": bool(re.search(r"\bpacket\s+loss|drop|dropping|ping|lag\b", low)),
                    "want_remediation": bool(re.search(r"\b(?:fix|flush|reset|change)\b", low)),
                },
            )

        vol_m = _SIMPLE_VOLUME_RE.search(clean)
        if vol_m:
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="simple_volume_control",
                turn_kind="new_request",
                domain="simple_action",
                entities={
                    "action": "volume",
                    "level": int(vol_m.group(1)) if vol_m.group(1) else None,
                    "direction": vol_m.group(2).lower() if vol_m.group(2) else None,
                    "mute": vol_m.group(3).lower() if vol_m.group(3) else None,
                },
            )

        open_m = _SIMPLE_OPEN_RE.match(clean)
        if open_m:
            target = open_m.group(1).strip()
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"open_app:{target}",
                turn_kind="new_request",
                domain="simple_action",
                entities={"action": "open_app", "target": target},
            )

        # Follow-up question on an active topic when phrased as a question
        if active_task is not None and (clean.endswith("?") or re.match(r"^(?:why|how|what|should\s+i|can\s+i|is\s+it)\b", low)):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"followup:{clean[:64]}",
                turn_kind="followup_question",
                domain=active_task.domain,
                resolved_references={"task_id": active_task.task_id, "topic": state.active_topic},
            )

        # Default general request (AOI reasoning / Personal OS)
        return InterpretedUtterance(
            raw_transcript=raw,
            interpreted_intent=f"general_request:{clean[:72]}",
            turn_kind="new_request",
            domain="general",
            entities={"prompt": clean},
        )


# ── Stream C: Structured Planning Engine ──────────────────────────────────────

class TaskPlanner:
    """Stream C: Builds minimal fast-path plans for simple requests and parallel DAG plans for complex goals."""

    @staticmethod
    def build_plan(
        conversation_id: str,
        interpreted: InterpretedUtterance,
        *,
        owner_client_id: str = "",
        desktop_connected: bool = False,
    ) -> TaskPlan:
        task_id = f"tsk-{uuid.uuid4().hex[:10]}"
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"

        if interpreted.domain == "simple_action":
            act = interpreted.entities.get("action")
            if act == "open_app":
                target = str(interpreted.entities.get("target") or "application")
                canon_target = _infer_known_app_label(target) or target
                step = PlanStep(
                    step_id="s1",
                    title=f"Open {canon_target}",
                    capability="local.launch_app",
                    executor_target=exec_target,
                    args={"target": canon_target},
                    risk_class="reversible_local",
                    completion_criteria="app_launch_verified",
                    timeout_s=10.0,
                )
                return TaskPlan(
                    task_id=task_id,
                    conversation_id=conversation_id,
                    goal=f"Open {canon_target}",
                    required_outcome=f"{canon_target} is open and verified",
                    target_app=canon_target,
                    domain="simple_action",
                    fast_path=True,
                    steps=[step],
                    owner_client_id=owner_client_id,
                )
            step = PlanStep(
                step_id="s1",
                title="Adjust system audio",
                capability="local.volume",
                executor_target=exec_target,
                args=dict(interpreted.entities),
                risk_class="reversible_local",
                completion_criteria="volume_updated",
                timeout_s=8.0,
            )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal="Adjust system audio",
                required_outcome="System volume updated",
                domain="simple_action",
                fast_path=True,
                steps=[step],
                owner_client_id=owner_client_id,
            )

        if interpreted.domain == "pc_diagnostics":
            steps: list[PlanStep] = [
                PlanStep(
                    step_id="s-cpu-ram",
                    title="Check CPU and memory usage",
                    capability="local.diag.cpu_ram",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="cpu_and_ram_metrics_observed",
                    timeout_s=12.0,
                ),
                PlanStep(
                    step_id="s-disk",
                    title="Check disk activity and capacity",
                    capability="local.diag.disk",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="disk_metrics_observed",
                    timeout_s=12.0,
                ),
                PlanStep(
                    step_id="s-processes",
                    title="Inspect background processes",
                    capability="local.diag.processes",
                    executor_target=exec_target,
                    args={"limit": 12},
                    risk_class="read_only",
                    completion_criteria="process_list_observed",
                    timeout_s=14.0,
                ),
            ]
            if interpreted.entities.get("want_startup"):
                steps.append(
                    PlanStep(
                        step_id="s-startup",
                        title="Inspect startup applications",
                        capability="local.diag.startup_apps",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="startup_apps_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("process_query"):
                pq = str(interpreted.entities["process_query"])
                pl = str(interpreted.entities.get("process_label") or pq)
                steps.append(
                    PlanStep(
                        step_id=f"s-proc-{pq}",
                        title=f"Inspect {pl} memory and CPU usage",
                        capability="local.diag.process_group",
                        executor_target=exec_target,
                        args={"target": pq, "label": pl},
                        risk_class="read_only",
                        completion_criteria="process_group_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_router"):
                steps.append(
                    PlanStep(
                        step_id="s-router",
                        title="Check local gateway and router reachability",
                        capability="local.diag.router_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="router_probe_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_packet_loss"):
                steps.append(
                    PlanStep(
                        step_id="s-pktloss",
                        title="Measure packet loss and jitter",
                        capability="local.diag.packet_loss",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="packet_loss_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_dns"):
                steps.append(
                    PlanStep(
                        step_id="s-dns",
                        title="Verify DNS resolution and latency",
                        capability="local.diag.dns_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="dns_probe_observed",
                        timeout_s=14.0,
                    )
                )
            diag_ids = [s.step_id for s in steps]
            steps.append(
                PlanStep(
                    step_id="s-synthesize",
                    title="Synthesize PC performance diagnosis",
                    capability="bridge.diag.synthesize",
                    executor_target="bridge",
                    depends_on=diag_ids,
                    risk_class="read_only",
                    completion_criteria="diagnosis_compiled",
                    timeout_s=10.0,
                )
            )
            if interpreted.entities.get("want_remediation"):
                steps.append(
                    PlanStep(
                        step_id="s-remediate",
                        title="Apply recommended cleanup or restart action",
                        capability="local.remediate.apply",
                        executor_target=exec_target,
                        depends_on=["s-synthesize"],
                        risk_class="destructive",
                        requires_approval=True,
                        completion_criteria="remediation_verified",
                        timeout_s=15.0,
                    )
                )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=interpreted.raw_transcript,
                required_outcome="Verified diagnosis of PC slowdown with evidence-backed findings",
                domain="pc_diagnostics",
                steps=steps,
                owner_client_id=owner_client_id,
            )

        if interpreted.domain == "network_diagnostics":
            steps = [
                PlanStep(
                    step_id="s-net-health",
                    title="Check local network connectivity and latency",
                    capability="local.diag.network_health",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="network_health_observed",
                    timeout_s=14.0,
                ),
                PlanStep(
                    step_id="s-dns",
                    title="Verify DNS resolution and latency",
                    capability="local.diag.dns_check",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="dns_probe_observed",
                    timeout_s=14.0,
                ),
            ]
            if interpreted.entities.get("want_router"):
                steps.append(
                    PlanStep(
                        step_id="s-router",
                        title="Check local gateway and router reachability",
                        capability="local.diag.router_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="router_probe_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_packet_loss"):
                steps.append(
                    PlanStep(
                        step_id="s-pktloss",
                        title="Measure packet loss and jitter",
                        capability="local.diag.packet_loss",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="packet_loss_observed",
                        timeout_s=14.0,
                    )
                )
            diag_ids = [s.step_id for s in steps]
            steps.append(
                PlanStep(
                    step_id="s-synthesize",
                    title="Synthesize network and DNS diagnosis",
                    capability="bridge.diag.synthesize",
                    executor_target="bridge",
                    depends_on=diag_ids,
                    risk_class="read_only",
                    completion_criteria="diagnosis_compiled",
                    timeout_s=10.0,
                )
            )
            if interpreted.entities.get("want_remediation"):
                steps.append(
                    PlanStep(
                        step_id="s-net-remediate",
                        title="Apply network or DNS fix",
                        capability="local.remediate.network",
                        executor_target=exec_target,
                        depends_on=["s-synthesize"],
                        risk_class="external_side_effect",
                        requires_approval=True,
                        completion_criteria="network_fix_verified",
                        timeout_s=15.0,
                    )
                )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=interpreted.raw_transcript,
                required_outcome="Verified network and DNS diagnosis",
                domain="network_diagnostics",
                steps=steps,
                owner_client_id=owner_client_id,
            )

        # General AOI query / assistant task (bounded timeout + plain-English label + inferred target app)
        inferred_app = _infer_known_app_label(interpreted.raw_transcript)
        return TaskPlan(
            task_id=task_id,
            conversation_id=conversation_id,
            goal=interpreted.raw_transcript,
            required_outcome="Conversational response grounded in AOI context",
            target_app=inferred_app,
            domain="general",
            fast_path=True,
            steps=[
                PlanStep(
                    step_id="s-aoi",
                    title="Thinking through your request",
                    capability="bridge.aoi.respond",
                    executor_target="bridge",
                    args={"prompt": interpreted.entities.get("prompt") or interpreted.raw_transcript},
                    risk_class="read_only",
                    completion_criteria="response_generated",
                    timeout_s=15.0,
                )
            ],
            owner_client_id=owner_client_id,
        )

    @staticmethod
    def build_addition_step(
        task: TaskPlan,
        interpreted: InterpretedUtterance,
        *,
        desktop_connected: bool = False,
    ) -> PlanStep | None:
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"
        cap = str(interpreted.entities.get("add_capability") or "")
        if cap == "local.diag.process_group":
            pq = str(interpreted.entities.get("process_query") or "chrome")
            pl = str(interpreted.entities.get("process_label") or pq)
            return PlanStep(
                step_id=f"s-proc-{pq}-{task.plan_version + 1}",
                title=f"Check {pl} memory and CPU usage",
                capability="local.diag.process_group",
                executor_target=exec_target,
                args={"target": pq, "label": pl},
                risk_class="read_only",
                completion_criteria="process_group_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.packet_loss":
            return PlanStep(
                step_id=f"s-pktloss-{task.plan_version + 1}",
                title="Measure packet loss and jitter",
                capability="local.diag.packet_loss",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="packet_loss_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.router_check":
            return PlanStep(
                step_id=f"s-router-{task.plan_version + 1}",
                title="Check local router and gateway health",
                capability="local.diag.router_check",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="router_probe_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.dns_check":
            return PlanStep(
                step_id=f"s-dns-{task.plan_version + 1}",
                title="Check DNS resolution health",
                capability="local.diag.dns_check",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="dns_probe_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.startup_apps":
            return PlanStep(
                step_id=f"s-startup-{task.plan_version + 1}",
                title="Inspect startup applications",
                capability="local.diag.startup_apps",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="startup_apps_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.disk":
            return PlanStep(
                step_id=f"s-disk-{task.plan_version + 1}",
                title="Check disk activity and capacity",
                capability="local.diag.disk",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="disk_metrics_observed",
                timeout_s=12.0,
            )
        # Fallback: additional AOI investigation step
        extra = str(interpreted.entities.get("addition_text") or interpreted.raw_transcript)
        return PlanStep(
            step_id=f"s-extra-{task.plan_version + 1}",
            title=f"Check additional requirement: {extra[:48]}",
            capability="bridge.aoi.subcheck",
            executor_target="bridge",
            args={"detail": extra},
            risk_class="read_only",
            completion_criteria="subcheck_observed",
            timeout_s=15.0,
        )


# ── Stream E: Observation & Honest Verification Engine ────────────────────────

class ExecutionObserver:
    """Stream E: Validates tool observations and compiles evidence-based findings."""

    @staticmethod
    def verify_observation(step: PlanStep, observation: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        """Never mark verified unless observation actually confirms completion with evidence."""
        if not isinstance(observation, dict):
            return False, "Invalid observation payload", {}
        if observation.get("ok") is False:
            err = str(observation.get("error") or observation.get("message") or "Step failed")
            return False, err, dict(observation)
        evidence = observation.get("evidence")
        if not isinstance(evidence, dict):
            evidence = {k: v for k, v in observation.items() if k not in {"ok", "summary", "error"}}
        if not evidence and not observation.get("summary"):
            return False, "No verification evidence returned", {}
        if step.capability == "local.spotify.search":
            cands = evidence.get("candidates") if isinstance(evidence.get("candidates"), list) else []
            ev_state = str(evidence.get("playback_state") or "")
            evidence["playback_verified"] = False
            if ev_state == "failed":
                return False, str(observation.get("summary") or "Spotify search could not be completed."), evidence
            if cands:
                evidence["playback_state"] = "candidates_ready"
            else:
                evidence["playback_state"] = "searching"
            return True, str(observation.get("summary") or f"Searched Spotify for {step.args.get('query', '')}."), evidence
        if step.capability == "local.media.status":
            playing = bool(evidence.get("playing"))
            title = str(evidence.get("title") or "").strip()
            artist = str(evidence.get("artist") or "").strip()
            if playing and title:
                evidence["playback_state"] = "playing"
                return True, f"Currently playing {title}{f' by {artist}' if artist else ''}.", evidence
            evidence["playback_state"] = "candidates_ready" if title else "searching"
            return True, str(observation.get("summary") or "Nothing is playing on Spotify right now."), evidence
        if step.capability == "local.spotify.play":
            is_search_only = bool(step.args.get("search_only"))
            ev_state = str(evidence.get("playback_state") or "")
            if ev_state == "awaiting_selection":
                evidence["playback_verified"] = False
                return True, str(observation.get("summary") or "Found multiple matches. Which version do you want?"), evidence
            obs_playing = evidence.get("playing") is True or observation.get("playing") is True
            obs_title = str(evidence.get("observed_title") or evidence.get("observedTitle") or "").strip()
            obs_artist = str(evidence.get("observed_artist") or evidence.get("observedArtist") or "").strip()
            req_query = str(step.args.get("entity") or step.args.get("query") or "").strip()
            sel_track = evidence.get("selected_track") if isinstance(evidence.get("selected_track"), dict) else {}
            sel_title = str(
                step.args.get("selected_title")
                or sel_track.get("title")
                or sel_track.get("track_name")
                or ""
            ).strip()
            raw_verified = bool(evidence.get("playback_verified") or evidence.get("playbackVerified"))
            # Never certify playback_verified without real GSMTC playing=True + non-empty matched title
            matched = bool(
                obs_playing
                and obs_title
                and (
                    not req_query
                    or spotify_media_matches_query(req_query, obs_title, obs_artist, selected_title=sel_title)
                )
            )
            if not is_search_only:
                if raw_verified and obs_playing and matched:
                    evidence["playback_state"] = "playback_verified"
                    evidence["playback_verified"] = True
                    evidence["execution_state"] = "VERIFIED"
                elif obs_playing and obs_title and not matched and req_query:
                    evidence["playback_state"] = "playing"
                    evidence["playback_verified"] = False
                    evidence["execution_state"] = "UNCONFIRMED"
                    evidence.setdefault("failed_stage", "playback_verification")
                    summary = f"Spotify is playing {obs_title or 'another track'} — could not confirm it matched {req_query}."
                    return False, summary, evidence
                elif evidence.get("opened_in_app") or evidence.get("openedInApp"):
                    evidence["playback_state"] = "playback_dispatched"
                    evidence["playback_verified"] = False
                    evidence["execution_state"] = "UNCONFIRMED"
                    evidence.setdefault("failed_stage", "playback_verification")
                    summary = str(observation.get("summary") or "Spotify received the request, but I couldn't confirm playback.")
                    return False, summary, evidence
                else:
                    evidence["playback_state"] = "failed"
                    evidence["playback_verified"] = False
                    evidence["execution_state"] = "FAILED"
                    evidence.setdefault("failed_stage", "playback_activation")
                    return False, str(observation.get("summary") or "Spotify did not confirm playback."), evidence
            else:
                evidence["playback_state"] = "candidates_ready"
                evidence["execution_state"] = "VERIFIED"
        summary = str(observation.get("summary") or f"{step.title} verified.").strip()
        evidence.setdefault("execution_state", "VERIFIED")
        return True, summary, evidence

    @staticmethod
    def synthesize_findings(task: TaskPlan, *, interim: bool = False) -> tuple[str, str, str]:
        """
        Synthesize honest visual & spoken findings solely from verified observations.
        Returns `(display_summary, spoken_summary, recommended_next_step)`.
        """
        verified_steps = [
            s for s in task.steps
            if s.status == "verified" and s.capability != "bridge.diag.synthesize"
        ]
        running_steps = [
            s for s in task.steps
            if s.status in {"started", "running", "awaiting_client"} and s.capability != "bridge.diag.synthesize"
        ]
        failed_steps = [
            s for s in task.steps
            if s.status == "failed" and s.capability != "bridge.diag.synthesize"
        ]

        if not verified_steps:
            if running_steps:
                names = ", ".join(s.title.lower() for s in running_steps[:3])
                msg = f"I'm still collecting the first readings for {names} — I'll share the cause as soon as the numbers come back."
                return msg, msg, ""
            if failed_steps:
                msg = f"I couldn't gather verified evidence yet: {failed_steps[0].error or 'diagnostic failed'}."
                return msg, msg, "Retry the failed check or inspect permissions."
            msg = "No observations have come back yet."
            return msg, msg, ""

        causes: list[tuple[int, str]] = []  # (severity_score, explanation)
        facts: list[str] = []
        next_step = ""

        for s in verified_steps:
            ev = s.verification_evidence or {}
            cap = s.capability
            if cap == "local.diag.cpu_ram":
                cpu = ev.get("cpu_percent")
                ram_pct = ev.get("ram_percent")
                ram_used = ev.get("ram_used_gb")
                ram_tot = ev.get("ram_total_gb")
                parts = []
                if isinstance(cpu, (int, float)):
                    parts.append(f"CPU is at {cpu:.0f}%")
                    if cpu >= 80:
                        causes.append((90, f"high CPU load ({cpu:.0f}%)"))
                if isinstance(ram_pct, (int, float)):
                    if isinstance(ram_used, (int, float)) and isinstance(ram_tot, (int, float)):
                        parts.append(f"memory is at {ram_pct:.0f}% ({ram_used:.1f} of {ram_tot:.0f} GB)")
                    else:
                        parts.append(f"memory is at {ram_pct:.0f}%")
                    if ram_pct >= 82:
                        causes.append((95, f"heavy memory pressure at {ram_pct:.0f}%"))
                if parts:
                    facts.append(", ".join(parts))

            elif cap == "local.diag.process_group":
                label = str(ev.get("label") or s.args.get("label") or s.args.get("target") or "target app")
                mem_mb = ev.get("memory_mb")
                cnt = ev.get("process_count")
                cpu_p = ev.get("cpu_percent")
                if isinstance(mem_mb, (int, float)):
                    mem_gb = mem_mb / 1024.0
                    mem_str = f"{mem_gb:.1f} GB" if mem_gb >= 1.0 else f"{mem_mb:.0f} MB"
                    cnt_str = f" across {int(cnt)} processes" if isinstance(cnt, (int, float)) and cnt > 0 else ""
                    facts.append(f"{label} is using {mem_str}{cnt_str}")
                    if mem_mb >= 1800:
                        causes.append((98, f"{label} using {mem_str}{cnt_str}"))
                        next_step = f"Close unused {label} tabs or restart {label} to free memory."
                elif isinstance(cpu_p, (int, float)) and cpu_p >= 35:
                    causes.append((88, f"{label} drawing {cpu_p:.0f}% CPU"))
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.processes":
                top = ev.get("top_memory") or ev.get("top_processes") or []
                if isinstance(top, list) and top:
                    first = top[0]
                    if isinstance(first, dict):
                        pname = str(first.get("name") or "top process")
                        pmb = first.get("memory_mb")
                        if isinstance(pmb, (int, float)):
                            pstr = f"{pmb / 1024.0:.1f} GB" if pmb >= 1024 else f"{pmb:.0f} MB"
                            facts.append(f"the top memory consumer is {pname} at {pstr}")
                            if pmb >= 2000:
                                causes.append((92, f"{pname} holding {pstr} of RAM"))
                                if not next_step:
                                    next_step = f"Review or restart {pname} to reclaim RAM."
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.disk":
                disks = ev.get("disks") or []
                high_disks = [
                    d for d in disks
                    if isinstance(d, dict) and isinstance(d.get("percent"), (int, float)) and d["percent"] >= 88
                ]
                if high_disks:
                    d0 = high_disks[0]
                    facts.append(f"drive {d0.get('mount', 'C:')} is {d0['percent']:.0f}% full")
                    causes.append((85, f"low free disk space on {d0.get('mount', 'C:')} ({d0['percent']:.0f}% full)"))
                    if not next_step:
                        next_step = f"Free up space on {d0.get('mount', 'C:')} to relieve paging pressure."
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.startup_apps":
                cnt = ev.get("count")
                if isinstance(cnt, int):
                    facts.append(f"{cnt} startup applications are enabled")
                    if cnt >= 10:
                        causes.append((65, f"{cnt} enabled startup apps slowing boot and background load"))
                        if not next_step:
                            next_step = "Disable unnecessary startup apps you don't need at sign-in."
                elif s.summary:
                    facts.append(s.summary)

            elif cap in {"local.diag.network_health", "local.diag.dns_check", "local.diag.router_check", "local.diag.packet_loss"}:
                loss = ev.get("packet_loss_pct")
                dns_ok = ev.get("dns_ok")
                gw_ok = ev.get("gateway_ok")
                rtt = ev.get("avg_rtt_ms")
                if gw_ok is False:
                    causes.append((99, "local router or gateway is unreachable"))
                    next_step = "Check your Wi-Fi or Ethernet link and restart the router."
                if dns_ok is False:
                    causes.append((96, "DNS resolution is failing while local network is up"))
                    next_step = "Switch to a secondary resolver like 1.1.1.1 or flush the DNS cache."
                if isinstance(loss, (int, float)) and loss >= 3.0:
                    causes.append((90, f"{loss:.1f}% packet loss detected"))
                    if not next_step:
                        next_step = "Test on Ethernet or inspect router congestion to clear the packet loss."
                if isinstance(rtt, (int, float)) and rtt >= 120.0:
                    causes.append((78, f"elevated latency averaging {rtt:.0f} ms"))
                if s.summary:
                    facts.append(s.summary)

            elif s.summary:
                facts.append(s.summary)

        causes.sort(key=lambda pair: pair[0], reverse=True)
        facts = list(dict.fromkeys(f for f in facts if f))
        lead_cause = causes[0][1] if causes else ""
        prefix = "So far, " if interim else ""

        if lead_cause:
            remaining_note = (
                f" I'm still finishing {len(running_steps)} remaining check{'s' if len(running_steps) != 1 else ''}."
                if interim and running_steps
                else ""
            )
            display_text = f"{prefix}the most likely cause is {lead_cause}. Observed: {'; '.join(facts[:4])}."
            if failed_steps:
                display_text += f" Note: {len(failed_steps)} check failed ({failed_steps[0].title})."
            if next_step and not interim:
                display_text += f" Recommended next step: {next_step}"
            spoken_text = f"{prefix}the most likely cause looks like {lead_cause}.{remaining_note}"
            if not interim and next_step:
                spoken_text += f" Would you like me to help with that, or should we {next_step[0].lower() + next_step[1:]}"
        else:
            joined = "; ".join(facts[:3]) if facts else "checked metrics look normal"
            remaining_note = (
                f" I'm still waiting on {len(running_steps)} more check{'s' if len(running_steps) != 1 else ''}."
                if interim and running_steps
                else ""
            )
            display_text = f"{prefix}everything checked looks within normal bounds ({joined})."
            if failed_steps:
                display_text += f" Note: {failed_steps[0].title} could not be verified ({failed_steps[0].error})."
            spoken_text = f"{prefix}nothing looks critically overloaded yet — {joined}.{remaining_note}"
            if not next_step and not interim:
                next_step = "Monitor for spikes or inspect a specific app if slowdowns return."

        return display_text, spoken_text, next_step


# ── Stream F: Dialogue & Progress Communication Policy ────────────────────────

class DialogueManager:
    """Stream F: Formats natural British English responses & enforces anti-spam progress policy."""

    MIN_PROGRESS_SPEECH_GAP_MS = 3500

    @staticmethod
    def compose_dialogue(
        *,
        category: ResponseCategory,
        display_text: str,
        spoken_override: str | None = None,
        response_id: str | None = None,
        priority: Literal["interactive", "background"] = "interactive",
    ) -> dict[str, Any]:
        rid = response_id or f"resp-{uuid.uuid4().hex[:10]}"
        intent_map = {
            "short_ack": "ack",
            "conversational_answer": "answer",
            "clarification_question": "clarification",
            "progress_update": "progress",
            "important_warning": "warning",
            "completion_summary": "summary",
            "detailed_explanation": "answer",
        }
        raw_spoken = spoken_override if spoken_override is not None else display_text
        composed = ConversationSpeechComposer.compose(
            raw_spoken,
            intent_kind=intent_map.get(category, "answer"),
        )
        spoken = composed.spoken_text if composed.speakable else ""
        try:
            from voice_engine import get_canonical_voice_config

            vcfg = get_canonical_voice_config()
            v_provider = str(vcfg.get("provider") or "deepgram")
            v_name = str(vcfg.get("voice") or "Jess")
            v_lang = str(vcfg.get("language") or "en-US")
        except Exception:
            v_provider, v_name, v_lang = "deepgram", "Jess", "en-US"
        return {
            "response_id": rid,
            "category": category,
            "priority": priority,
            "display_text": display_text,
            "spoken_text": spoken,
            "speakable": bool(spoken),
            "voice_provider": v_provider,
            "voice_name": v_name,
            "language": v_lang,
        }

    @classmethod
    def should_speak_progress(cls, state: ConversationState, *, important: bool = False) -> bool:
        if important:
            return True
        now = _now_ms()
        if state.speaking_active:
            return False
        return (now - state.last_progress_spoken_ms) >= cls.MIN_PROGRESS_SPEECH_GAP_MS


