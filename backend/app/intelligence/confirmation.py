"""Contextual multilingual confirmation engine and Unicode-safe text normalization."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

ConfirmationCategory = Literal[
    "AFFIRMATIVE",
    "NEGATIVE",
    "CORRECTION",
    "AMBIGUOUS",
    "UNRELATED",
    "OPT_OUT",
    "HUMAN_REQUEST",
]

# Spoken filler tokens safe to ignore at phrase boundaries during confirmation matching.
_FILLER_TOKENS = {"bhai", "bhaiya", "ji", "please", "pls", "plz", "sir", "madam", "buddy", "bro", "ok", "okay"}

_AFFIRMATIVE_EXACT: frozenset[str] = frozenset(
    {
        # English
        "yes",
        "yes please",
        "yes confirm",
        "yes confirm it",
        "yes correct",
        "yes that is correct",
        "yes send link",
        "correct",
        "thats correct",
        "that's correct",
        "ok",
        "okay",
        "okay go ahead",
        "ok go ahead",
        "go ahead",
        "go ahead with that",
        "sure",
        "sure do it",
        "do it",
        "confirm",
        "confirmed",
        "i confirm",
        "yep",
        "yeah",
        "please proceed",
        "proceed",
        "sounds good",
        "that works for me",
        "works for me",
        "yes schedule it",
        "schedule it",
        # Hinglish
        "haan",
        "haa",
        "han",
        "ha ok",
        "hn ok",
        "hnji",
        "hanji",
        "haan ji",
        "han ji",
        "haan bhai",
        "haan kar do",
        "haan kardo",
        "haan krdo",
        "haan kr do",
        "haan bhej do",
        "haan bhejo",
        "bhejo",
        "done hai",
        "haan pakka",
        "haan pakka kar do",
        "haan pakka kardo",
        "haan pakka krdo",
        "pakka",
        "pakka kar do",
        "pakka kardo",
        "pakka krdo",
        "ji haan",
        "ji han",
        "ji",
        "haan sahi hai",
        "haan yahi sahi hai",
        "yahi sahi hai",
        "sahi hai",
        "theek hai",
        "thik hai",
        "theek hai kar do",
        "thik hai kar do",
        "thik hai kardo",
        "bilkul",
        "ji bilkul",
        "kar do",
        "kardo",
        "krdo",
        "kar dijiye",
        "haan confirm kar do",
        "confirm kar do",
        "okay bhai kar do",
        "ok bhai kar do",
        # Hindi (Unicode NFC)
        "हाँ",
        "हां",
        "हाँ भेज दो",
        "हां भेज दो",
        "भेज दो",
        "कन्फर्म",
        "जी हाँ",
        "जी हां",
        "हाँ पक्का कर दो",
        "हां पक्का कर दो",
        "पक्का कर दो",
        "हाँ पक्का कर दीजिए",
        "पक्का कर दीजिए",
        "हाँ कर दो",
        "हां कर दो",
        "कर दो",
        "कर दीजिए",
        "ठीक है",
        "ठीक है कर दो",
        "ठीक है कर दीजिए",
        "जी बिल्कुल",
        "बिल्कुल",
        "हाँ सही है",
        "हाँ यही सही है",
        "यही सही है",
        "सही है",
        "जी",
        "हाँ शेड्यूल कर दीजिए",
        "शेड्यूल कर दीजिए",
        "हाँ कन्फर्म कर दो",
        "कन्फर्म कर दो",
        "हाँ कन्फर्म कर दीजिए",
        # Tamil (Unicode NFC)
        "ஆம்",
        "சரி",
        "ஆமாம்",
        "ஆம் சரி",
        "ஓகே",
        "சரி செய்யுங்கள்",
        "ஆம் உறுதி செய்கிறேன்",
        "உறுதி செய்கிறேன்",
        "சரி பண்ணுங்க",
        "ஆம் செய்யுங்கள்",
    }
)

_AFFIRMATIVE_PATTERNS = (
    re.compile(
        r"^(?:yes|yeah|yep|ok|okay|sure|confirm(?:ed)?)(?:\s+(?:please|confirm(?:ed)?(?:\s+(?:it|cancel|cancellation|rto|prepaid|reattempt|address))?|go\s+ahead|schedule\s+it|switch\s+it|send(?:\s+(?:the\s+)?link)?|mark\s+rto|cancel(?:\s+(?:it|the\s+order))?|do\s+it|proceed))+$"
    ),
    re.compile(r"^(?:ji\s+)?(?:haan|haa|han)(?:\s+(?:bhai|ji|bilkul|pakka|confirm(?:ed)?|theek\s+hai|yahi\s+sahi\s+hai|kar\s+do|kr\s+do|kardo|krdo|bhej\s+do|bhejo|kar\s+dijiye))+$"),
    re.compile(r"^(?:जी\s+)?(?:हाँ|हां|ठीक\s+है)?(?:\s*(?:ठीक\s+है|पक्का|कन्फर्म|शेड्यूल|बिल्कुल|यही\s+सही))*\s*(?:कर\s*दो|करो|कर\s*दीजिए|कर\s*दें|भेज\s*दो)$"),
    re.compile(r"^(?:जी\s+)?(?:हाँ|हां|बिल्कुल)\s+(?:पक्का|कन्फर्म|ठीक\s+है)$"),
    re.compile(r"^(?:ஆம்|ஆமாம்|சரி)(?:\s+(?:செய்யுங்கள்|பண்ணுங்க|உறுதி\s*செய்கிறேன்))$"),
)

_NEGATIVE_EXACT: frozenset[str] = frozenset(
    {
        "no",
        "nope",
        "wrong",
        "no dont do it",
        "no do not do it",
        "dont do it",
        "do not do it",
        "not yet",
        "nahi",
        "nahin",
        "nahi bhai",
        "abhi nahi",
        "mat karo",
        "mat karna",
        "abhi confirm mat karna",
        "confirm mat karna",
        "galat",
        "नहीं",
        "अभी नहीं",
        "मत करना",
        "मत करो",
        "अभी कन्फर्म मत करो",
        "कन्फर्म मत करो",
        "गलत",
        "இல்லை",
        "வேண்டாம்",
        "இப்போது வேண்டாம்",
        "தவறு",
    }
)

_STRONG_NEGATION_RE = re.compile(
    r"(?:"
    r"\b(?:no|nope|not|never|dont|don't|do\s+not|nahi|nahin|mat|galat)\b|"
    r"नहीं|मत|गलत|இல்லை|வேண்டாம்|தவறு"
    r")",
    re.IGNORECASE,
)

_UNCERTAINTY_OR_WAIT_RE = re.compile(
    r"(?:"
    r"\b(?:wait|maybe|not\s+sure|unsure|confused|let\s+me\s+think|maybe\s+later|later|if\s+possible|shayad|ruko|pakka\s+nahi(?:\s+hai)?|soch\s+ke|agar\s+ho\s+sake)\b|"
    r"रुको|शायद|पक्का\s*नहीं|अभी\s*पक्का\s*नहीं|सोच\s*(?:के|कर)|"
    r"காத்திருங்கள்|கொஞ்சம்\s*காத்திருங்கள்|நிச்சயமில்லை"
    r")",
    re.IGNORECASE,
)

_CONTRASTIVE_RE = re.compile(
    r"(?:"
    r"\b(?:but|instead|change|meant|lekin|par|magar|pehle)\b|"
    r"लेकिन|पर|मगर|बदल|पहले|ஆனால்|மாற்று"
    r")",
    re.IGNORECASE,
)

_HUMAN_REQUEST_RE = re.compile(
    r"(?:"
    r"\b(?:talk|speak|chat|connect(?:\s+me)?|transfer(?:\s+me)?|forward|hand\s*(?:me\s+)?over|escalate|put\s+me\s+(?:through|in\s+touch))\s+(?:to|with)\s+(?:a\s+|an\s+|the\s+|your\s+|some\s+|any\s+|live\s+|real\s+|actual\s+)?(?:human(?:\s+agent|\s+person)?|agent|real\s+person|actual\s+person|person|representative|executive|supervisor|manager|support(?:\s+team|\s+executive)?|customer\s+(?:care|support|service)(?:\s+team)?|someone|somebody)\b|"
    r"\b(?:someone|anybody|person|agent|representative)\s+(?:from\s+(?:your\s+)?)?(?:team|support)\s+(?:can\s+)?(?:help|assist|talk|speak|call|connect)\b|"
    r"\b(?:human\s+(?:agent|help|support|supervisor|representative|executive)|live\s+(?:agent|person|human|support)|real\s+(?:person|human)|actual\s+person|customer\s+(?:care|service|support)|support\s+(?:team|executive)|agent\s+please|connect\s+(?:to\s+)?(?:human|agent|support))\b|"
    r"\b(?:(?:agent|operator|customer\s+(?:care|support|service)|support(?:\s+team|\s+executive|\s+karmi)?|representative|(?:kisi\s+)?(?:asli\s+)?(?:insaan|insan|aadmi|admi|karmi)|human|grahak\s+seva(?:\s+adhikari)?)\s+(?:se|ko)\s+(?:baat|bat|connect|call\s+connect|line\s+par\s+lo)|(?:kisi\s+)?(?:insaan|insan|aadmi|admi|representative|karmi)\s+se\s+(?:connect|baat|bat)(?:\s+kar\w*)?|(?:human|agent|insaan|insan|aadmi|admi|support\s+(?:team|executive)|grahak\s+seva(?:\s+adhikari)?)\s+(?:ko\s+|se\s+)?(?:connect\s+kar\w*|line\s+par\s+lo)|(?:agent|human|customer\s+(?:care|support))\s+(?:chahiye|bulao|connect\s+kar\w*))\b|"
    r"कस्टमर\s*(?:केयर|सपोर्ट(?:\s*(?:टीम|अधिकारी))?)|ग्राहक\s*सेवा(?:\s*(?:अधिकारी|प्रतिनिधि))?|सपोर्ट\s*(?:टीम|कर्मचारी|अधिकारी)|एजेंट\s*(?:से\s*(?:\S+\s+){0,2}(?:बात|कनेक्ट|जोड़)|चाहिए)|(?:किसी\s+)?(?:असली\s+)?(?:इंसान|आदमी|व्यक्ति|कर्मचारी|प्रतिनिधि|स्टाफ)\s*(?:से\s+(?:\S+\s+){0,2}(?:बात|कनेक्ट|जोड़)|को\s+(?:\S+\s+){0,2}जोड़)|मानव\s*(?:सहायता|एजेंट)|सुपरवाइजर|"
    r"மனித\s*(?:உதவி|ஏஜென்ட்|முகவர்[\w\u0B80-\u0BFF]*)|முகவ[\w\u0B80-\u0BFF]*\s*(?:பேச|இணை)|ஏஜென்[ட்].*?(?:பேச|இணை|$)|ஏஜென்ட(?:ிடம்|ுடன்)?\s*பேச|கஸ்டமர்\s*கேர்|வாடிக்கையாளர்\s*சேவை|பிரதிநிதி\w*|நபரிடம்\s*பேச|மனிதரிடம்\s*பேச"
    r")",
    re.IGNORECASE,
)

_HUMAN_CLAUSE_SPLIT_RE = re.compile(
    r"[,;।.!?]+|\b(?:but|however|instead|though|lekin|par|magar)\b|पर|लेकिन|मगर|ஆனால்",
    re.IGNORECASE,
)

_HUMAN_NEGATION_RE = re.compile(
    r"(?:"
    r"\b(?:no|not|dont|don't|do\s+not|never|rather\s+not|would\s+rather\s+not|no\s+need\s+(?:to|for)|dont\s+need|don't\s+need|do\s+not\s+need|dont\s+want|don't\s+want|do\s+not\s+want|avoid|without|stop)\b|"
    r"\b(?:nahi|nahin|na|mat|zaroorat\s+nahi|jarurat\s+nahi|vendam|venda|venam|thevai\s*illai|thevaiyillai)\b|"
    r"नहीं|मत|ज़रूरत\s*नहीं|जरूरत\s*नहीं|बगैर|"
    r"வேண்டாம்|இல்லை|தேவையில்லை"
    r")",
    re.IGNORECASE,
)

_BOT_CONTRAST_PREFIX_RE = re.compile(
    r"(?:\b(?:no|not)\s+(?:a\s+)?(?:bot|ai|automated)\b|(?:bot|ai)\s+se\s+(?:nahi|nahin))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ConfirmationDecision:
    """Result of contextual confirmation classification."""

    category: ConfirmationCategory
    normalized_text: str
    has_question_mark: bool = False
    updated_slot: str | None = None
    updated_date: date | None = None
    switch_intent: str | None = None
    needs_new_schedule: bool = False
    reason: str = ""
    details: dict[str, Any] = field(default_factory=dict)


def normalize_confirmation_text(text: str) -> tuple[str, bool]:
    """Normalize text with NFC, stripping punctuation/symbols while preserving Indic marks.

    Crucially avoids treating Devanagari Danda ('।', U+0964) as a word character,
    while preserving combining vowel signs, anusvara, chandrabindu, and virama (category M*).
    Returns (normalized_text, has_question_mark).
    """
    nfc = unicodedata.normalize("NFC", text or "")
    has_q = "?" in nfc or "？" in nfc
    out_chars: list[str] = []
    for ch in nfc:
        cat = unicodedata.category(ch)
        if cat[0] in {"L", "M", "N"}:
            out_chars.append(ch.lower() if "A" <= ch <= "Z" else ch)
        elif ch.isspace():
            out_chars.append(" ")
        else:
            # Replace punctuation (e.g. comma, period, Devanagari Danda '।', apostrophe) cleanly.
            # Note: drop apostrophes inside English contractions ("don't" -> "dont", "that's" -> "thats").
            if ch in {"'", "’"}:
                continue
            out_chars.append(" ")
    cleaned = re.sub(r"\s+", " ", "".join(out_chars)).strip()
    return cleaned, has_q


def strip_edge_fillers(norm_text: str) -> str:
    """Remove polite filler words at phrase edges without discarding core negation or intent words."""
    tokens = norm_text.split()
    while len(tokens) > 1 and tokens[0] in _FILLER_TOKENS:
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1] in _FILLER_TOKENS:
        tokens = tokens[:-1]
    return " ".join(tokens)


_HUMAN_MENTION_FOR_NEG_RE = re.compile(
    r"(?:\b(?:agent|human|customer\s+(?:care|support)|representative|operator|insaan|insan|support\s+team|grahak\s+seva)\b|ग्राहक\s*सेवा|एजेंट|प्रतिनिधि|மனித|ஏஜென்ட்)",
    re.IGNORECASE,
)


def has_negated_human_mention(text: str) -> bool:
    """Return True when customer mentions human/agent only to decline transfer."""
    nfc = unicodedata.normalize("NFC", text or "")
    if not (_HUMAN_REQUEST_RE.search(nfc) or (_HUMAN_MENTION_FOR_NEG_RE.search(nfc) and _HUMAN_NEGATION_RE.search(nfc))):
        return False
    return not is_human_request(nfc)


def is_human_request(text: str) -> bool:
    """Return True if at least one un-negated clause requests human operator escalation."""
    nfc = unicodedata.normalize("NFC", text or "")
    if not _HUMAN_REQUEST_RE.search(nfc):
        return False
    clauses = [c.strip() for c in _HUMAN_CLAUSE_SPLIT_RE.split(nfc) if c and c.strip()]
    for clause in clauses:
        if not _HUMAN_REQUEST_RE.search(clause):
            continue
        cleaned_clause = _BOT_CONTRAST_PREFIX_RE.sub("", clause)
        if not _HUMAN_NEGATION_RE.search(cleaned_clause):
            return True
    return False


_EXPLICIT_BOOKING_REJECT_RE = re.compile(
    r"(?:"
    r"\b(?:dont|don't|do\s+not)\s+(?:book|schedule|proceed|confirm)\b|"
    r"\b(?:book|confirm|schedule)\s+mat\s+kar\w*\b"
    r")",
    re.IGNORECASE,
)

_TRUE_UNCERTAINTY_NO_OVERRIDE_RE = re.compile(
    r"(?:"
    r"\b(?:maybe|not\s+sure|unsure|confused|let\s+me\s+(?:think|check)|hold\s+on|maybe\s+later|later|if\s+possible|shayad|pakka\s+nahi(?:\s+hai)?|soch\s+ke|agar\s+ho\s+sake)\b|"
    r"शायद|पक्का\s*नहीं|अभी\s*पक्का\s*नहीं|सोच\s*(?:के|कर)|"
    r"நிச்சயமில்லை"
    r")",
    re.IGNORECASE,
)


def classify_confirmation_reply(
    text: str,
    *,
    pending_action: str | None,
    pending_payload: dict[str, Any] | None = None,
    extracted_slot: str | None = None,
    extracted_date: date | None = None,
    has_explicit_rto: bool = False,
    has_rto: bool = False,
    has_prepaid: bool = False,
    has_addr_marker: bool = False,
    has_negated_cancel: bool = False,
    is_ambiguous_hour: bool = False,
) -> ConfirmationDecision:
    """Classify a customer reply when an action is awaiting confirmation.

    Prioritizes safety (negations, uncertainty, questions, contrastive corrections)
    before recognizing affirmative consent.
    """
    norm, has_q = normalize_confirmation_text(text)
    if not norm:
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="empty_or_symbol_only",
        )

    if is_human_request(text):
        return ConfirmationDecision(
            category="HUMAN_REQUEST",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="explicit_human_request",
        )

    # Negated cancellation ("Don't cancel my order", "Cancel nahi karna", "कैंसिल नहीं करना"):
    # Check concrete cancellation of pending booking first ("nahi cancel nahi book mat karo").
    if _EXPLICIT_BOOKING_REJECT_RE.search(text) or _EXPLICIT_BOOKING_REJECT_RE.search(norm):
        return ConfirmationDecision(
            category="NEGATIVE",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="explicit_booking_rejection",
        )

    # Rejects pending RTO, or asks clarification safely for other pending actions when no replacement date/slot was supplied.
    if has_negated_cancel and extracted_slot is None and extracted_date is None:
        if pending_action == "rto":
            return ConfirmationDecision(
                category="NEGATIVE",
                normalized_text=norm,
                has_question_mark=has_q,
                reason="negated_cancel_rejects_rto",
            )
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="negated_cancel_without_rto",
        )

    if has_negated_human_mention(text) and extracted_slot is None and extracted_date is None and not has_rto and not has_prepaid and not has_addr_marker:
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="negated_human_transfer_clarify",
        )

    # Explicit uncertainty or deferral ("wait", "ruko", "maybe later", "अभी पक्का नहीं है", "நிச்சயமில்லை").
    # Do NOT treat leading "Wait no, deliver tomorrow afternoon instead" as pure hesitation when
    # a concrete non-uncertain replacement action/date/slot was provided!
    if (extracted_slot is None and extracted_date is None
            and re.search(r"(?:\bbaad\s+mei?n?\s+(?:dekhna|dekhenge|sochenge|bataunga|bataungi)\b|सोच\s*(?:के|कर)\s*बताऊं?गा|बताऊंगी)", text)):
        return ConfirmationDecision(
            category="NEGATIVE", normalized_text=norm, has_question_mark=has_q,
            reason="customer_postponed_decision",
        )

    has_concrete_override = (
        extracted_slot is not None
        or extracted_date is not None
        or has_prepaid
        or has_addr_marker
        or (has_explicit_rto and not has_negated_cancel)
    )
    has_leading_neg_no_uncert = bool(
        re.match(r"^(?:no|nope|nahi|nahin|नहीं|இல்லை)\b", norm)
        and not re.search(
            r"\b(?:not\s+sure|unsure|maybe|confused|shayad|soch\s+ke|later)\b|शायद|निச்சயமில்லை",
            norm,
        )
    )
    if (
        (
            _TRUE_UNCERTAINTY_NO_OVERRIDE_RE.search(text)
            or _TRUE_UNCERTAINTY_NO_OVERRIDE_RE.search(norm)
            or (
                (_UNCERTAINTY_OR_WAIT_RE.search(text) or _UNCERTAINTY_OR_WAIT_RE.search(norm))
                and not has_concrete_override
            )
        )
        and not has_leading_neg_no_uncert
    ):
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=has_q,
            reason="uncertainty_or_wait",
        )

    # Check corrections BEFORE plain negative or affirmative!
    # Examples: "Yes, change it to morning", "Kal nahi parso", "हाँ लेकिन सुबह करना",
    # "Yes but not tomorrow", "Pehle address change karna hai".
    if has_addr_marker and not pending_action == "address_update":
        return ConfirmationDecision(
            category="CORRECTION",
            normalized_text=norm,
            has_question_mark=has_q,
            switch_intent="address_update",
            reason="switch_to_address_update",
        )

    if has_prepaid and pending_action != "prepaid" and not _STRONG_NEGATION_RE.search(norm):
        return ConfirmationDecision(
            category="CORRECTION",
            normalized_text=norm,
            has_question_mark=has_q,
            switch_intent="prepaid",
            reason="switch_to_prepaid",
        )

    if (has_explicit_rto and pending_action != "rto" and not has_negated_cancel) or (
        has_rto and pending_action != "rto" and not _STRONG_NEGATION_RE.search(norm)
    ):
        return ConfirmationDecision(
            category="CORRECTION",
            normalized_text=norm,
            has_question_mark=has_q,
            switch_intent="rto",
            reason="switch_to_rto",
        )

    if (
        pending_action == "prepaid"
        and extracted_date is None
        and extracted_slot is None
        and re.search(
            r"\b(?:payment|prepaid|online)\b.{0,12}\b(?:nahi|nahin|mat|not)\b|\bcash\s+(?:dunga|doonga|dega|denge|on\s+delivery|cod)\b",
            norm,
            re.IGNORECASE,
        )
    ):
        return ConfirmationDecision(
            category="NEGATIVE",
            normalized_text=norm,
            has_question_mark=has_q,
            switch_intent="cod_reattempt",
            reason="rejected_prepaid_for_cod",
        )

    if pending_action == "reattempt":
        has_neg = bool(_STRONG_NEGATION_RE.search(norm))
        has_contrast = bool(_CONTRASTIVE_RE.search(text) or _CONTRASTIVE_RE.search(norm))
        if extracted_slot is not None or extracted_date is not None:
            # If negative/contrastive rejects date/slot WITHOUT giving a valid replacement, require fresh schedule!
            # Example: "Yes but not tomorrow", "Haan lekin kal nahi", "हाँ, लेकिन शाम को नहीं।", "நாளை வேண்டாம்"
            # Wait: distinguish "No, I meant evening" (positive slot override) vs "हाँ, लेकिन शाम को नहीं।" (negated slot)!
            if has_neg and extracted_slot is not None:
                neg_slot_match = re.search(
                    r"(morning|afternoon|evening|subah|subhe|subha|dopahar|dopher|shaam|sham|sam|सुबह|दोपहर|शाम|காலை|மதியம்|மாலை)\s*(?:ko|mein|me|को|में)?\s*(?:nahi|nahin|mat|नहीं|मत|வேண்டாம்)",
                    text,
                    re.IGNORECASE,
                )
                neg_slot_tok = (neg_slot_match.group(1).lower() if neg_slot_match else "")
                neg_slot_norm = (
                    "morning" if neg_slot_tok in {"morning", "subah", "subhe", "subha", "सुबह", "காலை"}
                    else ("afternoon" if neg_slot_tok in {"afternoon", "dopahar", "dopher", "दोपहर", "மதியம்"}
                          else ("evening" if neg_slot_tok else ""))
                )
                # Reject pending slot ONLY when customer negated that same slot without providing a different replacement slot afterwards.
                if neg_slot_match and neg_slot_norm == extracted_slot and not re.search(
                    r"(?:nahi|nahin|not|नहीं)\s*[^,।]{0,16}(?:morning|afternoon|evening|subah|subhe|subha|dopahar|dopher|shaam|sham|sam|सुबह|दोपहर|शाम)",
                    text,
                    re.IGNORECASE,
                ):
                    return ConfirmationDecision(
                        category="CORRECTION",
                        normalized_text=norm,
                        has_question_mark=has_q,
                        needs_new_schedule=True,
                        reason="rejected_slot_needs_new_schedule",
                    )
            if has_neg and extracted_date is None and extracted_slot is not None:
                # Check if slot came from contrastive rejection like "shyam ko nahi" vs "shaam nahi subah"
                if re.search(
                    r"(?:morning|afternoon|evening|subah|dopahar|shaam|sham|सुबह|दोपहर|शाम|காலை|மதியம்|மாலை)\s*(?:ko|mein|me|को|में)?\s*(?:nahi|nahin|mat|नहीं|मत|வேண்டாம்)",
                    text,
                    re.IGNORECASE,
                ) or re.search(
                    r"(?:not|no)\s+(?:in\s+(?:the\s+)?)?(?:morning|afternoon|evening)(?!\s+(?:works|is\s+better|better|prefer|instead|ko|chahiye|please)\b)",
                    text,
                    re.IGNORECASE,
                ):
                    if not re.search(
                        r"(?:nahi|nahin|mat|not|no)\s*[, ]*(?:morning|afternoon|evening|subah|subhe|subha|dopahar|dopher|shaam|sham|sam)(?:\s+(?:works|is\s+better|better|prefer|instead|ko|chahiye))?",
                        text,
                        re.IGNORECASE,
                    ):
                        return ConfirmationDecision(
                            category="CORRECTION",
                            normalized_text=norm,
                            has_question_mark=has_q,
                            needs_new_schedule=True,
                            reason="rejected_slot_needs_new_schedule",
                        )
            if has_neg and extracted_date is not None and re.search(
                r"(?:(?:\b(?:today|tomorrow|kal|kl|aaj|aj)\b|कल|आज|நாளை)\s*,?\s*(?:\b(?:nahi|nahin|mat|not)\b|नहीं|मत|வேண்டாம்)|(?:not|no)\s+(?:today|tomorrow))",
                text,
                re.IGNORECASE,
            ) and not re.search(
                r"(?:parso|prso|parson|day\s+after|परसों|நாளை மறுநாள்|(?:nahi|not)\s+(?:aaj|aj|today)\s+(?:nahi|not)\s+(?:kal|kl|tomorrow))",
                text,
                re.IGNORECASE,
            ):
                # Do not misclassify leading "Wait no tomorrow afternoon" as rejecting tomorrow when it explicitly gives a replacement slot.
                leading_wait_no_replacement = bool(
                    extracted_slot is not None
                    and re.match(r"^(?:wait\s+)?no\s+(?:today|tomorrow)\s+(?:morning|afternoon|evening)\b", norm)
                )
                # Check whether a replacement day appeared AFTER negating an earlier day ("aaj nahi kal").
                after_neg = re.search(
                    r"\b(?:aaj|aj|today|kal|kl|tomorrow)\b[^,।]{0,12}\b(?:nahi|nahin|mat|not)\s+(?:kal|kl|parso|prso|tomorrow|day\s+after)"
                    r"|\b(?:not|no|nahi|nahin)\s+(?:today|aaj|aj)\s*[, ]+(?:tomorrow|kal|kl|parso|prso|day\s+after|monday|tuesday|wednesday|thursday|friday|saturday)\b",
                    text,
                    re.IGNORECASE,
                )
                if not after_neg and not leading_wait_no_replacement:
                    return ConfirmationDecision(
                        category="CORRECTION",
                        normalized_text=norm,
                        has_question_mark=has_q,
                        needs_new_schedule=True,
                        reason="rejected_day_needs_new_schedule",
                    )

            if (
                has_contrast
                and extracted_date is not None
                and extracted_slot is None
                and str((pending_payload or {}).get("date") or "") == extracted_date.isoformat()
            ):
                return ConfirmationDecision(
                    category="CORRECTION",
                    normalized_text=norm,
                    has_question_mark=has_q,
                    needs_new_schedule=True,
                    reason="contrastive_same_date_incomplete",
                )

            return ConfirmationDecision(
                category="CORRECTION",
                normalized_text=norm,
                has_question_mark=has_q,
                updated_date=extracted_date,
                updated_slot=extracted_slot,
                reason="reattempt_slot_or_date_correction",
            )

        if has_contrast:
            if is_ambiguous_hour:
                return ConfirmationDecision(
                    category="CORRECTION",
                    normalized_text=norm,
                    has_question_mark=has_q,
                    updated_date=extracted_date,
                    updated_slot=None,
                    reason="contrastive_ambiguous_hour_asks_slot",
                )
            if has_neg:
                return ConfirmationDecision(
                    category="NEGATIVE",
                    normalized_text=norm,
                    has_question_mark=has_q,
                    reason="contrastive_with_negation_rejects_pending",
                )
            return ConfirmationDecision(
                category="AMBIGUOUS",
                normalized_text=norm,
                has_question_mark=has_q,
                reason="contrastive_marker_without_replacement_clarifies",
            )

    if pending_action in {"address_update", "prepaid", "rto"} and (
        extracted_date is not None or extracted_slot is not None
    ):
        return ConfirmationDecision(
            category="CORRECTION",
            normalized_text=norm,
            has_question_mark=has_q,
            switch_intent="reattempt",
            updated_date=extracted_date,
            updated_slot=extracted_slot,
            reason="switch_pending_to_reattempt",
        )

    # Question marks ("पक्का?", "Sure?", "OK?") MUST trigger contextual clarification, never booking.
    if has_q:
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=True,
            reason="question_mark_in_reply",
        )

    # Explicit negative checks (exact or containing strong negation marker).
    if norm in _NEGATIVE_EXACT or _STRONG_NEGATION_RE.search(norm):
        return ConfirmationDecision(
            category="NEGATIVE",
            normalized_text=norm,
            has_question_mark=False,
            reason="negative_confirmation",
        )

    # Contrastive conjunction without replacement ("हाँ लेकिन...") -> ambiguous, never confirm.
    if _CONTRASTIVE_RE.search(text) or _CONTRASTIVE_RE.search(norm):
        return ConfirmationDecision(
            category="AMBIGUOUS",
            normalized_text=norm,
            has_question_mark=False,
            reason="contrastive_marker_blocks_affirmative",
        )

    # Affirmative recognition (strictly gated after negation/uncertainty/question/correction).
    core = strip_edge_fillers(norm)
    if norm in _AFFIRMATIVE_EXACT or core in _AFFIRMATIVE_EXACT:
        return ConfirmationDecision(
            category="AFFIRMATIVE",
            normalized_text=norm,
            has_question_mark=False,
            reason="affirmative_exact_or_filler_trimmed",
        )

    if any(rx.match(norm) or rx.match(core) for rx in _AFFIRMATIVE_PATTERNS):
        return ConfirmationDecision(
            category="AFFIRMATIVE",
            normalized_text=norm,
            has_question_mark=False,
            reason="affirmative_pattern_match",
        )

    if pending_action == "rto" and (
        re.match(
            r"^(?:yes|yeah|yep|ok|okay|sure|confirm|haan|haa|han|ji)(?:\s+(?:cancel(?:\s+kar\s*do)?|rto))+$",
            core,
        )
        or re.match(
            r"^(?:जी\s+)?(?:हाँ|हां)(?:\s+(?:कैंसल|रद्द|वापस)(?:\s*(?:कर\s*दो|करो|कर\s*दीजिए))?)+$",
            core,
        )
    ):
        return ConfirmationDecision(
            category="AFFIRMATIVE",
            normalized_text=norm,
            has_question_mark=False,
            reason="affirmative_rto_confirmation",
        )

    return ConfirmationDecision(
        category="AMBIGUOUS",
        normalized_text=norm,
        has_question_mark=False,
        reason="unmatched_reply_while_awaiting_confirmation",
    )
