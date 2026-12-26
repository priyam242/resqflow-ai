"""Context-aware local semantic interpretation and targeted clarification analyzer."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from ..conversation.domain.events import ConfidenceBand
from .language import LanguageCode
from .normalization import NormalizedTextResult, normalize_customer_text

SpeechActType = Literal[
    "question",
    "command",
    "conditional",
    "negation",
    "hesitation",
    "help_or_confusion",
    "statement",
]
ReferencedObjectType = Literal[
    "order",
    "schedule",
    "address",
    "payment",
    "sms_updates",
    "previous_request",
    "unknown",
]
TargetedClarifyType = Literal[
    "cancel_or_schedule",
    "payment_options",
    "schedule_deferral",
    "out_of_home_schedule",
    "help_overview",
]


@dataclass(frozen=True)
class SemanticAnalysis:
    """Structured local semantic summary (zero raw PII or arbitrary text echoed)."""

    normalized: NormalizedTextResult
    language: LanguageCode
    speech_act: SpeechActType
    referenced_object: ReferencedObjectType
    has_negation: bool
    has_uncertainty: bool
    cue_tags: tuple[str, ...] = field(default_factory=tuple)
    candidate_intent: str | None = None
    confidence_band: ConfidenceBand = "low"
    targeted_clarify_type: TargetedClarifyType | None = None
    reason_codes: tuple[str, ...] = field(default_factory=tuple)


_QUESTION_RE = re.compile(
    r"\?|\b(?:what|how|why|when|where|which|can\s+i|could\s+i|should\s+i|is\s+it|will\s+it|kya|kaise|kab|kyu|kyun)\b|क्या|कैसे|कब|எப்படி|ஏன்|என்ன",
    re.IGNORECASE,
)
_CONFUSION_OR_HELP_RE = re.compile(
    r"(?:"
    r"\b(?:samajh\s+(?:nahi|nahin)\s+aa\s*raha|samajh\s+me\s+nahi|kuch\s+samajh\s+nahi|don't\s+understand|do\s+not\s+understand|didn't\s+understand|did\s+not\s+understand|not\s+understanding|confused|explain\s+(?:karo|kardo|please)|guide\s+me|kya\s+karna\s+hai|help\s+me\s+understand)\b|"
    r"(?:समझ\s*नहीं|क्या\s*करना\s*है|पुரியவில்லை)"
    r")",
    re.IGNORECASE,
)
_PREVIOUS_REQUEST_CANCEL_RE = re.compile(
    r"(?:"
    r"\b(?:cancel|drop|undo|revert|forget|skip|ignore)\s+(?:my\s+|the\s+|that\s+)?(?:previous|earlier|last|old|pehle\s+wala)\s+(?:request|schedule|booking|slot|time|update)\b|"
    r"\b(?:jo\s+)?pehle\s+(?:bola|kaha|bata\w*|diya|select)\s+(?:tha\s+)?(?:woh?\s+|wo\s+)?(?:rehne\s+do|rhne\s+do|cancel(?:\s+karo|\s+kardo)?|mat\s+karo|hatao)\b|"
    r"\b(?:purana|previous)\s+(?:request|schedule|plan|time)\s+(?:rehne\s+do|cancel|mat\s+karo|change)\b|"
    r"पहले\s*(?:वाला|जो\s*बोला\s*था)\s*(?:रहने\s*दो|रद्द|बदल)"
    r")",
    re.IGNORECASE,
)
_CANCEL_DELIVERY_ATTEMPT_RE = re.compile(
    r"\b(?:cancel|skip|stop)\s+(?:today'?s|tomorrow'?s|kal\s+ka|aaj\s+ka|that|this)\s+(?:delivery\s+)?(?:attempt|slot|visit|schedule)\b"
    r"|\b(?:cancel|nahi\s+chahiye)\s+(?:delivery|reattempt)\s+(?:slot|time)\b",
    re.IGNORECASE,
)
_PAYMENT_NOT_READY_RE = re.compile(
    r"(?:"
    r"\b(?:payment|cash|money|paise|paisa|cod|amount|fund|balance)\b[^,।;.]{0,24}\b(?:abhi\s+)?(?:nahi\s+hai|nahi|ready\s+nahi|short|issue|problem|arranged\s+nahi)\b|"
    r"\b(?:no\s+cash|cash\s+not\s+ready|don't\s+have\s+(?:cash|money|payment)|do\s+not\s+have\s+(?:cash|money)|unable\s+to\s+pay\s+(?:now|today|cod))\b|"
    r"(?:पैसे\s*(?:नहीं|तैयार\s*नहीं)|कैश\s*(?:नहीं|नही)|பணம்\s*(?:இல்லை|தயாரில்லை))"
    r")",
    re.IGNORECASE,
)
_DEFER_DELAY_RE = re.compile(
    r"(?:"
    r"\b(?:thoda|thodi|slightly|a\s+bit)\s+(?:late|delay|postpone|aage)\b|"
    r"\b(?:delivery|parcel|order)\b[^,।;.]{0,20}\b(?:late\s+kardo|late\s+karo|delay\s+kardo|postpone(?:\s+kardo|\s+karo)?|extend\s+karo|aage\s+badha)\b|"
    r"\b(?:baad\s+mein|baad\s+me)\s+(?:bhej\s+dena|bhejna|deliver\s+karna|lana)\b|"
    r"\b(?:need\s+more\s+time|push\s+(?:it\s+)?back|postpone\s+(?:the\s+)?delivery)\b|"
    r"(?:थोड़ा\s*लेट|देर\s*से\s*भेज|बाद\s*में\s*भेज|தாமதமாக)"
    r")",
    re.IGNORECASE,
)
_OUT_OF_HOME_NO_SLOT_RE = re.compile(
    r"(?:"
    r"\b(?:ghar\s+(?:pe|par)\s+nahi|not\s+(?:at\s+)?home|away\s+from\s+home|out\s+of\s+(?:home|station|town)|bahar\s+(?:hu|hoon|hun|hai))\b|"
    r"घर\s*पर\s*नहीं|बाहर\s*हूँ|வீட்டில்\s*இல்லை"
    r")",
    re.IGNORECASE,
)
_STANDALONE_CANCEL_AMBIGUOUS_RE = re.compile(
    r"^\s*(?:cancel|rto|return)\s*[.?!]*\s*$",
    re.IGNORECASE,
)


def analyze_customer_semantics(
    raw_text: str,
    *,
    language: LanguageCode,
    state: str,
    has_explicit_date_or_slot: bool = False,
    has_negated_cancel: bool = False,
) -> SemanticAnalysis:
    """Analyze normalized non-PII semantic structure before rule/fallback/clarify branching."""
    norm_res = normalize_customer_text(raw_text)
    norm = norm_res.normalized_text
    lower = norm.lower()

    is_question = bool(_QUESTION_RE.search(norm))
    has_negation = bool(
        re.search(
            r"\b(?:no|not|dont|don't|never|cannot|can't|cant|won't|wont|nahi|nahin|mat|wrong|refuse|decline)\b|नहीं|मत|இல்லை|வேண்டாம்",
            lower,
        )
    )
    has_uncertainty = bool(
        re.search(
            r"\b(?:maybe|perhaps|might|unsure|not\s+sure|confused|shayad|pata\s+nahi|think|check)\b|शायद|पता\s*नहीं|நிச்சயமில்லை",
            lower,
        )
    )

    if is_question:
        speech_act: SpeechActType = "question"
    elif _CONFUSION_OR_HELP_RE.search(norm):
        speech_act = "help_or_confusion"
    elif re.search(r"\b(?:if|only\s+if|agar|jab|unless|until|when\s+i)\b", lower):
        speech_act = "conditional"
    elif has_uncertainty:
        speech_act = "hesitation"
    elif has_negation:
        speech_act = "negation"
    elif re.search(r"\b(?:please|kindly|karo|kardo|bhejo|bhej\s+do|update|change|cancel|return|pay|send)\b", lower):
        speech_act = "command"
    else:
        speech_act = "statement"

    ref_object: ReferencedObjectType = "unknown"
    if _PREVIOUS_REQUEST_CANCEL_RE.search(norm):
        ref_object = "previous_request"
    elif re.search(r"\b(?:sms|message|messages|notification|notifications|updates|alerts|opt[\s-]*out|unsubscribe)\b", lower):
        ref_object = "sms_updates"
    elif re.search(r"\b(?:address|pincode|pata|location)\b|पता|முகவரி", norm, re.IGNORECASE):
        ref_object = "address"
    elif re.search(r"\b(?:payment|prepaid|pay|upi|cash|paise|paisa|cod)\b|पैसे|कैश|ऑनलाइन|பணம்", norm, re.IGNORECASE):
        ref_object = "payment"
    elif re.search(r"\b(?:delivery|attempt|slot|morning|afternoon|evening|today|tomorrow|kal|aaj|parso|reschedule|reattempt|subah|dopahar|shaam)\b|कल|आज|परसों|सुबह|दोपहर|शाम|நாளை", norm, re.IGNORECASE):
        ref_object = "schedule"
    elif re.search(r"\b(?:order|parcel|shipment|package|item|product)\b|ऑर्डर|पार्सल|ஆர்டர்|பார்சல்", norm, re.IGNORECASE):
        ref_object = "order"

    cue_tags: list[str] = []
    if norm_res.has_corrections:
        cue_tags.append("typo_normalized")

    # 1. Explicit confusion or assistance request -> never stage destructive proposal.
    if _CONFUSION_OR_HELP_RE.search(norm):
        cue_tags.append("confusion_or_help_cue")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act="help_or_confusion",
            referenced_object=ref_object,
            has_negation=has_negation,
            has_uncertainty=True,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="medium",
            targeted_clarify_type="help_overview",
            reason_codes=("targeted_clarify_help_overview",),
        )

    # 2. Previous proposal/request rollback (must NEVER become an order RTO).
    if _PREVIOUS_REQUEST_CANCEL_RE.search(norm):
        cue_tags.append("keep_previous_cue")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="previous_request",
            has_negation=has_negation,
            has_uncertainty=has_uncertainty,
            cue_tags=tuple(cue_tags),
            candidate_intent="reject_pending" if state == "awaiting_confirmation" else "clarify",
            confidence_band="high" if state == "awaiting_confirmation" else "medium",
            targeted_clarify_type=None if state == "awaiting_confirmation" else "schedule_deferral",
            reason_codes=("previous_request_rollback",),
        )

    # 3. Cancel today's/tomorrow's attempt (slot issue, NOT order RTO unless explicit order return).
    if _CANCEL_DELIVERY_ATTEMPT_RE.search(norm) and ref_object != "order":
        cue_tags.append("defer_or_delay_cue")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="schedule",
            has_negation=has_negation,
            has_uncertainty=has_uncertainty,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="medium",
            targeted_clarify_type="schedule_deferral",
            reason_codes=("attempt_cancellation_targeted_schedule",),
        )

    # 4. Bare single-word "cancel" / "cncl" / "return" with NO object and NO action suffix -> clarify target!
    if _STANDALONE_CANCEL_AMBIGUOUS_RE.match(norm) and not has_negated_cancel:
        cue_tags.append("ambiguous_cancel_stem")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="unknown",
            has_negation=has_negation,
            has_uncertainty=True,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="low",
            targeted_clarify_type="cancel_or_schedule",
            reason_codes=("targeted_clarify_cancel_or_schedule",),
        )

    # 5. COD cash / payment unavailability ("payment abhi nahi hai") -> offer prepaid link or reschedule.
    if _PAYMENT_NOT_READY_RE.search(norm) and not re.search(r"\b(?:link|prepaid|online\s+pay|upi)\b", lower):
        cue_tags.append("payment_issue_cue")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="payment",
            has_negation=has_negation,
            has_uncertainty=has_uncertainty,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="medium",
            targeted_clarify_type="payment_options",
            reason_codes=("targeted_clarify_payment_options",),
        )

    # 6. Deferral / delay ("delivery thodi late krdo", "baad mein bhejna") without concrete date+slot.
    if _DEFER_DELAY_RE.search(norm) and not has_explicit_date_or_slot:
        cue_tags.append("defer_or_delay_cue")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="schedule",
            has_negation=has_negation,
            has_uncertainty=has_uncertainty,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="medium",
            targeted_clarify_type="schedule_deferral",
            reason_codes=("targeted_clarify_schedule_deferral",),
        )

    # 7. Out-of-home / unavailable at home notice with no replacement date/slot or later-try Gate 3 cue.
    if _OUT_OF_HOME_NO_SLOT_RE.search(norm) and not has_explicit_date_or_slot and not re.search(
        r"\b(?:later|try|baad\s+mein|baad\s+me|dubara|phir\s+se)\b|बाद\s*में|दोबारा",
        norm,
        re.IGNORECASE,
    ):
        cue_tags.append("out_of_home")
        return SemanticAnalysis(
            normalized=norm_res,
            language=language,
            speech_act=speech_act,
            referenced_object="schedule",
            has_negation=True,
            has_uncertainty=has_uncertainty,
            cue_tags=tuple(cue_tags),
            candidate_intent="clarify",
            confidence_band="medium",
            targeted_clarify_type="out_of_home_schedule",
            reason_codes=("targeted_clarify_out_of_home",),
        )

    return SemanticAnalysis(
        normalized=norm_res,
        language=language,
        speech_act=speech_act,
        referenced_object=ref_object,
        has_negation=has_negation,
        has_uncertainty=has_uncertainty,
        cue_tags=tuple(cue_tags),
        candidate_intent=None,
        confidence_band="low",
        targeted_clarify_type=None,
        reason_codes=(),
    )


# Evaluate both matching views. Correcting spelling cannot grant consent.
_RTO_CONFLICT = re.compile(
    r"\b(?:cancel|return|rto)\b.{0,55}\b(?:mat|(?:nahi|nahin|nhi)(?!\s+chahiye)|not|no thanks|"
    r"notifications?|reminders?|alerts?|messages?|updates?|texts?|sms|emails?|"
    r"if|unless|only when|later|just curious|just checking)\b"
    r"|\b(?:if|unless|how (?:can|do|to)|what (?:if|happens)|tell me how to|"
    r"mat|nahi|nahin|nhi|dont|don't|do not|never)\b(?:(?!\bordered\b).){0,55}\b(?:cancel|return|rto)\b"
    r"|\b(?:can|could|may) (?:i|we)\b.{0,45}\b(?:cancel|return)\b"
    r"|\bkeep (?:my |the |this )?(?:order|delivery|parcel|shipment)\b"
    r"|(?:रद्द|कैंसिल|कैंसल).{0,25}(?:मत|नहीं)|(?:मत|नहीं)\s*(?:रद्द|कैंसिल|कैंसल)",
    re.I,
)
_RTO_PAUSE = re.compile(
    r"\b(?:wait|hold off|changed my mind|let me (?:check|think)|if|unless|"
    r"ruk\w*|ruko|abhi nahi|not now|later|keep (?:the |my )?order)\b|[?？]|"
    r"रुक|इंतज़ार|अभी नहीं|வேண்டாம்", re.I
)


# Negation in a completed refusal clause targets the parcel or the original
# purchase. Preserve all later clauses for cancellation and safety checks.
_REFUSAL_PREFIX = re.compile(
    r"^(?:(?:i\s+)?(?:don't|dont|do not)\s+want\s+(?:it|this|(?:this|the|my)\s+(?:order|parcel|shipment))"
    r"(?:\s+(?:anymore|any more|now))?|(?:maine\s+)?order\s+(?:hi\s+)?(?:nahi|nahin|nhi)\s+kiya(?:\s+tha)?)"
    r"\s*[,.;!।]+\s*(?=(?:please\s+)?(?:cancel|return|rto)\b)", re.I
)


def rto_conflict(text: str, *, pending: bool) -> bool:
    from .normalization import normalize_customer_text
    for value in (text, normalize_customer_text(text).normalized_text):
        value = " ".join(value.lower().replace("’", "'").split())
        if not pending:
            value = _REFUSAL_PREFIX.sub("", value, count=1)
        if _RTO_CONFLICT.search(value) or (pending and _RTO_PAUSE.search(value)):
            return True
    return False
