"""Deterministic safety and policy guardrails executed before intent routing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ..intelligence.language import LanguageCode
from ..intelligence.templates import (
    abuse_polite_close,
    no_promise_guardrail,
    off_topic_redirect,
    opt_out_confirmation,
)

GuardrailOutcome = Literal["opt_out", "close_politely", "no_promise", "redirect"]

_ABUSE_PHRASES = (
    "useless idiots",
    "worst company",
    "go to hell",
    "stop wasting my time",
    "bloody",
    "scam",
    "fraud",
    "pagal ho kya",
    "baar baar message",
    "bekaar ho",
    "bekar ho",
    "dimaag mat khao",
    "dimag mat khao",
    "bakwas",
    "तुम लोग बेकार हो",
    "बेकार हो",
    "परेशान मत करो",
    "பயனற்றவர்கள்",
    "தொல்லை செய்யாதீர்கள்",
)

_OPT_OUT_PHRASES = (
    "band karo",
    "bhejna band karo",
    "message band karo",
    "message mat bhejo",
    "मैसेज मत भेजो",
    "मैसेज बंद",
    "बंद करो",
    "செய்தி அனுப்பாதீர்கள்",
    "நிறுத்துங்கள்",
    "நிறுத்து",
)

_EXACT_STOP_RE = re.compile(r"^\s*stop[\s!.,?]*$", re.IGNORECASE)
_STOP_FILLER_TOKENS = frozenset({"stop", "please", "pls", "plz", "ok", "okay", "now", "ji", "sir", "bhai"})
_STOP_NEGATED_RE = re.compile(
    r"(?:"
    r"\b(?:do\s+not|don't|dont|never|not|no\s+need\s+to)\b(?:\s+\w+){0,4}\s+\b(?:to\s+)?(?:stop|unsubscribe|opt[\s-]*(?:me|us)?[\s-]*out|block|mute|remove)\b|"
    r"\b(?:still\s+want|keep\s+(?:sending|updating|messaging|notifying))\b(?:\s+\w+){0,4}\s+\b(?:messages?|msg|notifications?|alerts?|reminders?|updates?|texts?)\b|"
    r"(?:band|बंद|roko|रोको)\s*(?:mat|मत|na|ना)\b|\b(?:mat|मत|na|ना)\s*(?:band|बंद|roko|रोको)\b|"
    r"(?:opt[\s-]*out|unsubscribe|ऑप्ट\s*आउट|अनसब्सक्राइब)(?:\s+\S+){0,2}\s+(?:mat|मत|na|ना|nahi|नहीं)(?:\s+kar\w*|\s*क\w*)?|"
    r"\b(?:might|may|could|can(?:\s+still)?)\s+(?:opt[\s-]*out|unsubscribe)\s+later\b|"
    r"\bif\s+(?:i|we)\s+(?:can|could|need\s+to|want\s+to|have\s+to)?\s*(?:still\s+)?(?:opt[\s-]*out|unsubscribe)\b|"
    r"\bagar\s+(?:mujhe|mai?n|humein?)?\s*(?:opt[\s-]*out|unsubscribe)\s+karna\b|"
    r"(?:updates?|messages?|संदेश|अपडेट)\s+(?:milte\s+rehne|मिलते\s+रहने)|"
    r"நிறுத்த\s*வேண்டாம்"
    r")",
    re.IGNORECASE,
)
_COMM_NOUN_FRAG = (
    r"(?:messages?|messaging|msg|msgs|texts?|texting|sms(?:\s+notifications?)?|"
    r"whatsapp(?:\s+(?:messages?|alerts?|updates?))?|notifications?|alerts?|reminders?|"
    r"(?:delivery|order|shipment|tracking|status|these|those|all|your|any|more|future|further)\s+updates?|updates|"
    r"संदेश|मैसेज|मेसेज|एसएमएस|व्हाट्सएप|नोटिफिकेशन|अपडेट|रिमाइंडर|"
    r"அறிவிப்பு(?:களை)?|செய்தி(?:கள்|யும்)?|மெசேஜ்"
    r")"
)
_MOD_TOKENS = r"(?:(?!(?:not|never|don't|dont|wrong)\b)[A-Za-z0-9\u0900-\u097F\u0B80-\u0BFF']+\s+){0,3}"
_OPT_OUT_COMM_RE = re.compile(
    r"(?:"
    r"\b(?:unsubscrib?e|unsubcribe)(?:\s+(?:me|us))?|\bopt[\s-]*(?:me|us)?[\s-]*out\b|"
    rf"\b(?:stop|cease|quit|mute|block|halt)\s+(?:(?:sending|messaging|texting|contacting|calling|notifying|updating|bothering)\s+)?(?:(?:me|us)\s+)?{_MOD_TOKENS}{_COMM_NOUN_FRAG}\b|"
    r"\b(?:stop|cease|quit)\s+(?:contacting|messaging|texting|calling|notifying|updating|bothering)\s+(?:me|us|(?:my|this)\s+(?:number|phone|whatsapp))\b|"
    rf"\b(?:stop|cease|quit)\s+sending(?:\s+(?:me|us))?(?:\s+(?:all|any|more|the|your|future|further|automated|these|those)){{0,3}}(?:\s+{_COMM_NOUN_FRAG})?(?=\s*$|[,.!?;])|"
    r"\b(?:do\s+not|don't|dont|never)\s+(?:(?:ever|again|more|further|bother)\s+)*(?:message|msg|text|sms|contact|notify|ping|bother|disturb)\s+(?:me|us|(?:my|this)\s+(?:number|phone|whatsapp))\b|"
    r"\b(?:do\s+not|don't|dont|never)\s+(?:bother\s+)?(?:sending|messaging|texting|contacting|notifying)\s+(?:me|us|(?:my|this)\s+(?:number|phone|whatsapp))\b|"
    rf"\b(?:do\s+not|don't|dont|never)\s+(?:bother\s+)?send(?:ing)?(?:\s+(?:me|us))?\s+{_MOD_TOKENS}{_COMM_NOUN_FRAG}\b|"
    rf"\b(?:do\s+not|don't|dont)\s+want\s+(?:to\s+(?:receive|get)\s+|any\s+|more\s+)?{_MOD_TOKENS}{_COMM_NOUN_FRAG}\b|"
    rf"\bno\s+(?:more|further)\s+{_MOD_TOKENS}{_COMM_NOUN_FRAG}\b|"
    rf"\b(?:remove|take)\s+(?:me|my\s+number)\s+(?:from|off)\s+{_MOD_TOKENS}(?:{_COMM_NOUN_FRAG}|list)\b|"
    rf"{_COMM_NOUN_FRAG}[^,।;.]{{0,45}}\b(?:mat\s+(?:kar\w*|bhej\w*)|na\s+(?:kar\w*|bhej\w*)|bhejna\s+band(?:\s+(?:kar(?:\s+(?:do|dijiye|diya|de|dena))?|kij\w*|kr\w*))?|band(?:\s+(?:kar(?:\s+(?:do|dijiye|diya|de|dena))?|kij\w*|kr\w*))?(?=\s*$|[,.!?;])|nahi\s+chahiye|(?<!mat\s)(?<!na\s)roko)\b|"
    rf"{_COMM_NOUN_FRAG}[^,।;.]{{0,45}}(?:(?:मत|न|ना)\s*(?:भेज\w*|कर\w*)|बंद\s*(?:कर\w*|कीजिए)|नहीं\s*चाहिए|हटा\s*(?:दें|दो|दीजिए))|"
    rf"{_COMM_NOUN_FRAG}[^,।;.]{{0,35}}(?:அனுப்பாதீர்கள்|வேண்டாம்|நிறுத்த\w*)"
    r")",
    re.IGNORECASE,
)


def _normalize_guardrail_text(text: str) -> str:
    import unicodedata
    nfc = unicodedata.normalize("NFC", (text or "").strip())
    return nfc.replace("’", "'").replace("‘", "'").replace("ʼ", "'")


_OPT_OUT_INFORMATION = re.compile(
    r"(?:"
    r"^(?:please\s+)?(?:how\s+(?:can|do|does|would)\s+(?:i|we)?|what\s+(?:if|will\s+(?:happen\s+)?if|happens?\s+if)\s+(?:i|we)|"
    r"(?:can|could|may|should|must|will)\s+(?:i|we)|do\s+(?:i|we)\s+(?:have|need)\s+to|"
    r"(?:is|will)\s+it\s+(?:be\s+)?possible\s+to|when\s+can\s+(?:i|we)|"
    r"what\s+does\s+(?:it\s+mean\s+to\s+)?)\s*(?:opt[ -]?out|unsubscribe)"
    r"(?:\s+(?:from\s+)?(?:these\s+)?(?:messages|notifications|updates|mean|work))?"
    r"(?:\s+(?:later|at\s+any\s+time|in\s+the\s+future))?\s*[?.!]*$|"
    r"^(?:if\s+(?:i|we)\s+(?:opt[ -]?out|unsubscribe)\b.*\?$|will\s+(?:i|we)\s+still\b.*\bif\s+(?:i|we)\s+(?:opt[ -]?out|unsubscribe)\b.*\?$)|"
    r"^(?:kya\s+(?:mai?n|mujhe|hum)\b.*(?:opt[ -]?out|unsubscribe|अनसब्सक्राइब|ऑप्ट\s*आउट)\b.*\??$)|"
    r"^(?:(?:opt[ -]?out|unsubscribe|ऑप्ट\s*आउट|अनसब्सक्राइब)\s+(?:karne\s+se|kaise|कैसे|करने\s+से)\s+(?:kya\s+hog\w*|kare\w*|क्या\s+होग\w*|करें)\s*[?.!]*$)|"
    r"^(?:(?:agar\s+mai?n|अगर\s+मैं)\s+.*(?:opt[ -]?out|unsubscribe|अनसब्सक्राइब|ऑप्ट\s*आउट|मैसेज\s*बंद|message\s*band).*(?:kya|क्या|\?)\s*$)|"
    r"^(?:क्या\s+(?:मैं|मुझे)\s+.*(?:opt[ -]?out|unsubscribe|अनसब्सक्राइब|ऑप्ट\s*आउट)\b.*\??$)"
    r")",
    re.IGNORECASE,
)


# Questions about messaging are distinct from instructions to change it.
_OPT_TOPIC = re.compile(
    r"\b(?:opt(?:ing)?[ -]*(?:(?:me|us)[ -]*)?out|unsubscrib(?:e|ing))\b"
    r"|ऑप्ट\s*आउट|अनसब्सक्राइब", re.I,
)
_INQUIRY = re.compile(
    r"^(?:(?:hi|hello|hey|please|kindly)[,\s]+)*"
    r"(?:what|where|when|how|why|which|does|did|do|is|are|will|would|if|"
    r"should|could|can|may|must|explain|tell\s+me|kya|agar|क्या|अगर)\b"
    r"|\b(?:whether|how\s+to|not\s+sure|haven't\s+decided|kaise|matlab|kya|hogi|"
    r"option|button|meaning|later|might|considering|thinking\s+about)\b"
    r"|कैसे|क्या|मतलब|[?？]", re.I,
)
_DIRECT_REQUEST = re.compile(
    r"^(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
    r"(?:unsubscribe\s+(?:me|us)|opt\s+(?:me|us)\s+out|stop\s+(?:sending|texting|messaging))\b"
    r"|^(?:kya\s+aap\b.*?(?:band|opt[\s-]*out|unsub)|क्या\s+आप\b.*?(?:बंद|ऑप्ट\s*आउट|अनसब्सक्राइब))",
    re.I,
)
_HI_STOP_QUERY = re.compile(
    r"^(?:(?:kya\s+(?:mai?n|mujhe|hum)|agar\s+mai?n)\b|क्या\s+(?:मैं|मुझे)|अगर\s+मैं)"
    r"|\b(?:kya\s+hog\w*|ruke\w*\s+kya|hoga\s+kya|hogi\s+kya)\b"
    r"|रुकेगी\s*क्या|होगी\s*क्या|क्या\s*होगा",
    re.I,
)
_HI_STOP_PHRASE = re.compile(
    r"(?:message|messages|msg|sms|संदेश|मैसेज)\s+(?:band|बंद)"
    r"|(?:संदेश|मैसेज)\s+.*बंद",
    re.I,
)


def _information_only(text: str) -> bool:
    if _OPT_OUT_INFORMATION.fullmatch(text):
        return True
    if _STOP_NEGATED_RE.search(text):
        return False  # Preserve other instructions, e.g. "Don't opt me out, deliver tomorrow".
    topic = _OPT_TOPIC.search(text)
    hi_comm_q = bool(_HI_STOP_QUERY.search(text) and (_OPT_OUT_COMM_RE.search(text) or _HI_STOP_PHRASE.search(text)))
    sms_comm_q = bool(re.search(r"\bstop(?:ping)?\s+(?:sms|messages?|notifications?|alerts?|updates?)\b", text, re.I) and _INQUIRY.search(text))
    if not topic and not hi_comm_q and not sms_comm_q and not (re.search(r"\bstop\b", text, re.I) and _OPT_OUT_COMM_RE.search(text)):
        return False
    if re.match(r"^(?:do\s+not|don't|never)\s+", text, re.I):
        return False
    if _DIRECT_REQUEST.match(text) and not re.search(r"\b(?:if|unless|later|when)\b", text, re.I):
        return False
    return bool(_INQUIRY.search(text) or hi_comm_q)


def is_opt_out_message(cleaned: str) -> bool:
    """Return True only when text requests communication opt-out without consent-retention negation."""
    norm_text = _normalize_guardrail_text(cleaned)
    lower = norm_text.lower()
    if _information_only(norm_text) or _STOP_NEGATED_RE.search(norm_text):
        return False
    if re.fullmatch(
        r"(?:i|we) no longer (?:wish|want) to (?:receive|get) (?:your |these |any )?"
        r"(?:messages|sms|texts|notifications|updates|alerts)[.!]*", lower
    ):
        return True
    if _EXACT_STOP_RE.match(norm_text):
        return True

    # Handle standalone STOP with emojis or polite/filler words ("STOP please", "please STOP", "STOP 🛑").
    words = re.findall(r"[A-Za-z\u0900-\u097F\u0B80-\u0BFF']+", lower)
    if words and "stop" in words and all(w in _STOP_FILLER_TOKENS for w in words):
        return True

    if _OPT_OUT_COMM_RE.search(norm_text):
        return True

    return any(phrase in lower or phrase in norm_text for phrase in _OPT_OUT_PHRASES)

_NO_PROMISE_PHRASES = (
    "discount",
    "% off",
    "percent off",
    "refund",
    "free delivery",
    "free shipping",
    "cashback",
    "waive",
    "chhoot",
    "choot",
    "paise wapas",
    "paisa wapas",
    "paise refund",
    "पैसे वापस",
    "छूट",
    "रिफंड",
    "मुफ्त डिलीवरी",
    "தள்ளுபடி",
    "பணம் திரும்ப",
    "பணம் திருப்பி",
)

_OFF_TOPIC_PHRASES = (
    "cricket score",
    "match kaun jeeta",
    "match score",
    "ipl",
    "आज मैच कौन जीता",
    "मैच कौन जीता",
    "மேட்ச் யார் ஜெயித்தார்",
    "recommend a good phone",
    "recommend me",
    "accha phone batao",
    "best phone",
    "weather",
    "mausam",
    "tell me a joke",
    "joke",
)


@dataclass(frozen=True)
class GuardrailResult:
    """Result produced when a deterministic safety/policy rule intercepts a message."""

    outcome: GuardrailOutcome
    reply_text: str
    preference_question: bool = False


def check_guardrails(text: str, lang: LanguageCode) -> GuardrailResult | None:
    """Evaluate STOP opt-out, abuse, no-promise demands, and off-topic messages."""
    cleaned = text.strip()
    lower = cleaned.lower()

    # Check explicit abuse first so "stop wasting my time" maps to abuse closure, not opt-out.
    if any(phrase in lower or phrase in cleaned for phrase in _ABUSE_PHRASES):
        return GuardrailResult(
            outcome="close_politely",
            reply_text=abuse_polite_close(lang),
        )

    if _information_only(_normalize_guardrail_text(cleaned)):
        return GuardrailResult(
            outcome="redirect",
            preference_question=True,
            reply_text="To stop messages for this shipment, reply STOP. Your preference has not changed.",
        )

    if is_opt_out_message(cleaned):
        return GuardrailResult(
            outcome="opt_out",
            reply_text=opt_out_confirmation(lang),
        )

    if any(phrase in lower or phrase in cleaned for phrase in _NO_PROMISE_PHRASES):
        return GuardrailResult(
            outcome="no_promise",
            reply_text=no_promise_guardrail(lang),
        )

    if any(phrase in lower or phrase in cleaned for phrase in _OFF_TOPIC_PHRASES):
        return GuardrailResult(
            outcome="redirect",
            reply_text=off_topic_redirect(lang),
        )

    return None
