"""Gate 1: Context-aware deterministic Python rules for multilingual intent & slot extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..schemas.tms import SlotType, validate_ist_reattempt_date
from .confirmation import (
    classify_confirmation_reply,
    has_negated_human_mention,
    is_human_request,
    normalize_confirmation_text,
)
from .language import detect_language
from .normalization import normalize_customer_text
from .semantic_interpreter import analyze_customer_semantics

IST_TZ = ZoneInfo("Asia/Kolkata")

_PINCODE_TOKEN_RE = re.compile(r"\b(\d{5,6})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_DELIVERY_NEGATION_RE = re.compile(
    r"(?:"
    r"\b(?:do\s+not|don't|dont|never|cannot|can't|cant|won't|wont)\b(?:\s+\w+){0,3}\s+\b(?:send|deliver|delivery|attempt|reattempt|come|today|tomorrow|morning|afternoon|evening|\d{4}-\d{2}-\d{2})\b|"
    r"\b(?:will\s+not|won't|wont)\s+be\s+(?:at\s+)?(?:home|here|there|available)\b|"
    r"\b(?:not\s+on|no\s+delivery)\b|"
    r"\b(?:not|never)\s+(?:on\s+)?(?:today|tomorrow|kal|aaj|parso|morning|afternoon|evening|subah|dopahar|shaam|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|"
    r"\b(?:(?:not\s+at\s+home|not\s+available|available\s+nahi)\s+(?:today|tomorrow|kal|aaj|rah\w+|hoon|hu|hun|on\s+\w+)|(?:ghar\s+(?:pe|par)\s+nahi)\s+(?:rah\w+|hoon|hu|hun|mil\w+)|nahi\s+(?:rah\w+|mil\w+|aa\s+paunga))\b|"
    r"\b(?:today|tomorrow|aaj|kal|parso|morning|afternoon|evening|subah|dopahar|shaam|sham)\b[^,।;.]{0,24}\b(?:mat|na\s+(?:bhej|aana|deliver)|nahi\s+(?:bhej|aana|deliver|karna|rah\w+|mil\w+|hoon|hu|hun)|not)\b|"
    r"\b(?:today|tomorrow|aaj|kal|parso|morning|afternoon|evening|subah|dopahar|shaam|sham)\b(?:\s+(?:ko|mein|me))?\s+\b(?:mat|nahi|nahin|not)\b(?=\s*$|[,.!।?])|"
    r"\b(?:mat|nahi|nahin|na)\s+(?:deliver\w*|aana|aao|rakhna|bhejiye)\b|"
    r"(?<!cancel\s)(?<!return\s)(?<!pay\s)(?<!prepaid\s)(?<!payment\s)(?<!address\s)(?<!pata\s)(?<!baat\s)(?<!band\s)\b(?:mat|nahi|nahin|na)\s+(?:karna|kardo)\b|"
    r"(?<!prepaid\s)(?<!link\s)(?<!payment\s)(?<!address\s)\b(?:mat|nahi|nahin|na)\s+(?:bhej\w*)\b|"
    r"(?<!prepaid\s)(?<!link\s)(?<!payment\s)\b(?:bhej\w*|deliver\w*|delivery|aana)\s+(?:mat|nahi|nahin)\b|"
    r"(?:मत\s*(?:भेज\w*|आना|आइए|दीजिए)|(?<!रद्द\s)(?<!कैंसिल\s)(?<!कैंसल\s)(?<!वापस\s)(?<!बंद\s)मत\s*(?:करना|करो)|(?:भेज\w*|डिलीवरी|आना)\s*मत)|"
    r"(?:आज|कल|परसों|सुबह|दोपहर|शाम)[^,।;.]{0,24}(?:मत|नहीं\s*(?:भेज\w*|आना|चाहिए|रहूँगा|रहूंगा|मिलूँगा))|"
    r"(?:घर पर नहीं|उपलब्ध नहीं|வீட்டில் இல்லை|இருக்க மாட்டேன்)|"
    r"(?:அனுப்பாதீர்கள்|வராதீர்கள்|பண்ணாதீர்கள்|அனுப்ப\s*வேண்டாம்)"
    r")",
    re.IGNORECASE,
)

_CONTRASTIVE_DAY_CORRECTION_RE = re.compile(
    r"(?:"
    r"(?:\b(?:kal|kl|aaj|aj|today|tomorrow)\b|कल|आज|நாளை)\s*,?\s*(?:\b(?:nahi|nahin|mat|not)\b|नहीं|मत|வேண்டாம்)\s*,?\s*(?:\b(?:parso|prso|parson|day\s+after(?:\s+tomorrow)?|tomorrow|kal|kl)\b|परसों|कल|நாளை மறுநாள்)|"
    r"\b(?:nahi|nahin|not)\s+(?:aaj|aj|today)\s*(?:,|\s)*\b(?:nahi|nahin|not)\s+(?:kal|kl|tomorrow)\b"
    r")",
    re.IGNORECASE,
)

_CONTRASTIVE_SLOT_CORRECTION_RE = re.compile(
    r"(?:"
    r"\b(?:morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b[^,।]{0,12}\b(?:nahi|nahin|mat|not)\b[^,।]{0,12}\b(?:morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b|"
    r"(?:सुबह|दोपहर|शाम)[^,।]{0,12}(?:नहीं|मत)[^,।]{0,12}(?:सुबह|दोपहर|शाम)|"
    r"(?:காலை|மதியம்|மாலை)[^,।]{0,14}(?:இல்லை|வேண்டாம்)[^,।]{0,14}(?:காலை|மதியம்|மாலை)"
    r")",
    re.IGNORECASE,
)

_NEGATED_CANCEL_RE = re.compile(
    r"(?:"
    r"\b(?:don't|dont|do\s+not|not|never|no|won't|wont|cannot|can't|cant|refuse|refusing|decline|declining|reject|rejecting|avoid|avoiding|stop(?:\s+the)?)\b(?:\s+\w+){0,6}\s+\b(?:cancel(?:l?ed|ing)?|cancellation|return(?:ed|ing)?|rto|send\s+back)\b|"
    r"\b(?:cancel(?:l?ed)?|cancellation|return(?:ed)?|rto|wapas)\b(?:\s+(?:it|order|karna|karni|karne))?\s+\b(?:nahi\s+kar\w*|nahi(?!\s+chahiye)|nahin|mat|not)\b|"
    r"(?:कैंसिल|कैंसल|रद्द|वापस)(?:\s+(?:करना|करने|बिल्कुल|एकदम|प्लीज|ज़रा|जरा|भी|तो))*\s*(?:नहीं\s*(?:करना|कर\s*दें|चाहिए)?|मत|करने\s+के\s+लिए\s+नहीं)|"
    r"(?:ரத்து|திருப்பி)\s*(?:செய்ய\s*)?(?:வேண்டாம்|இல்லை)"
    r")",
    re.IGNORECASE,
)

_META_STOP_OR_NEGATED_ACTION_RE = re.compile(
    r"(?:"
    r"\b(?:stop|don't|dont|do\s+not|never|no\s+need\s+to)\b(?:\s+\w+){0,4}\s+\b(?:changing|change|modifying|modify|updating|update|cancelling|canceling|cancellation|wrong\s+address|delivery\s+date|date|pay\s+online|prepaid|talking|talk|speak|agent|human|opt[\s-]*out|unsubscribe|sending\s+notifications|block\s+(?:my\s+)?messages)\b|"
    r"\b(?:still\s+want|keep\s+sending)\b(?:\s+\w+){0,4}\s+\b(?:delivery\s+updates|updates|messages)\b|"
    r"\b(?:messages?|msg|updates?|alerts?|whatsapp\s+updates?|मैसेज|अपडेट)\s+(?:band|बंद|roko|रोको)\s+(?:mat|मत)|"
    r"\b(?:delivery\s+date|date)\s+(?:change\s+)?(?:mat|nahi)\b"
    r")",
    re.IGNORECASE,
)

_POSITIVE_OBJECT_RTO_RE = re.compile(
    r"\b(?:(?:c|k)ancel|return|refus(?:e|ed|ing))\s+(?:this\s+|the\s+|my\s+)?(?:order|parcel|shipment|package|delivery|item|product)(?:\s+back)?\b"
    r"|\b(?:order|parcel|shipment|package|item)\s+(?:return(?:ed)?|cancel(?:led|ed)?|wapas)(?:\s+(?:karna|kardo|karo|back))?\b"
    r"|\b(?:order|parcel|shipment)\s+(?:c|k)ancel\b.{0,24}\breturn\b"
    r"|\b(?:order|parcel|shipment)\s+வேண்டாம்",
    re.IGNORECASE,
)

_OBJECT_SHIPMENT_REFUSAL_RE = re.compile(
    r"(?:"
    r"\b(?:don't|dont|do\s+not)\s+want\s+(?:this\s+|the\s+|my\s+)?(?:order|parcel|delivery|shipment|package|item|product|it)\b(?!\s+(?:returned|cancelled|canceled))|"
    r"\b(?:ab\s+)?nahi\s+lena(?:\s+mujhe)?\b|"
    r"^\s*(?:mujhe\s+|mujhko\s+)?(?:yeh?\s+)?nahi\s+chahiye[\s!.,?]*$|"
    r"^\s*(?:मुझे\s+)?(?:यह\s+)?नहीं\s+चाहिए[\s!.,?।]*$"
    r")",
    re.IGNORECASE,
)

_CANCEL_INFO_QUERY_RE = re.compile(
    r"(?:"
    r"\b(?:what\s+happens?\s+if|if\s+i|how\s+(?:do|can)\s+i|will\s+stopping|asked\s+about)\b[^?.\n]{0,40}\b(?:cancel(?:ling|ing|lation)?|rto|return)\b|"
    r"^\s*can\s+i\s+cancel\b[^?.\n]{0,30}\??\s*$|"
    r"\b(?:kya\s+hoga|agar\s+mai?n)\b[^?.\n]{0,30}\bcancel\b|"
    r"\bcancel\s+ke\s+baare\s+mein\b"
    r")",
    re.IGNORECASE,
)

_AMBIGUOUS_DELIVERY_RE = re.compile(
    r"(?:"
    r"\b(?:maybe|not\s+sure|unsure|confused|shayad|dekhte\s+hain|dekh\s+ke|bata(?:unga|ungi))\b|"
    r"\b(?:or\s+not|ya\s+nahi|ya\s+na)\b|"
    r"\b(?:today|tomorrow|aaj|kal|parso)\s+(?:or|ya)\s+(?:today|tomorrow|aaj|kal|parso)\b|"
    r"सुबह\s*या\s*शाम|शाम\s*या\s*सुबह|कुछ\s*पता\s*नही?|देखते\s*हैं|देखकर\s*बता|"
    r"शायद|या नहीं|நிச்சயமில்லை"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_RTO_VERB_RE = re.compile(
    r"(?:"
    r"\b(?:(?:c|k)ancel|return|rto|wapas|never\s+ordered|didn't\s+order|did\s+not\s+order|not\s+ordered)\b|"
    r"(?<!kal\s)(?<!aaj\s)(?<!parso\s)(?<!today\s)(?<!tomorrow\s)\b(?:mujhe\s+)?delivery\s+nahi\s+chahiye\b|"
    r"ऑर्डर नहीं किया|वापस|रद्द|कैंसल|नहीं\s+चाहिए|नहीं\s+लेना|ஆர்டர் செய்யவில்லை|திருப்பி|ரத்து"
    r")",
    re.IGNORECASE,
)

_AFFIRMATIVE_EXACT = {
    "yes",
    "yes correct",
    "correct",
    "ok",
    "okay",
    "sure",
    "confirm",
    "confirmed",
    "yep",
    "yeah",
    "go ahead",
    "haan",
    "han",
    "haan sahi hai",
    "sahi hai",
    "theek hai",
    "thik hai",
    "kar do",
    "kardo",
    "haan kar do",
    "हाँ",
    "हाँ सही है",
    "सही है",
    "ठीक है",
    "बिल्कुल",
    "जी हाँ",
    "जी",
    "ஆம்",
    "ஆம் சரி",
    "சரி",
    "ஓகே",
}

_NEGATIVE_EXACT = {
    "no",
    "nope",
    "wrong",
    "nahi",
    "nahin",
    "galat",
    "नहीं",
    "गलत",
    "இல்லை",
    "தவறு",
}

_RTO_PHRASES = (
    "never ordered",
    "didn't order",
    "did not order",
    "not ordered",
    "cancel it",
    "cancel order",
    "cancel my order",
    "cancel the order",
    "cancel this order",
    "return it",
    "return order",
    "return the order",
    "return this parcel",
    "send it back",
    "send back",
    "rto",
    "order hi nahi kiya",
    "maine order nahi kiya",
    "order maine nahi kiya",
    "maine nahi order kiya",
    "order nahi chahiye",
    "parcel nahi chahiye",
    "delivery nahi chahiye",
    "item nahi chahiye",
    "product nahi chahiye",
    "ye nahi chahiye",
    "yeh nahi chahiye",
    "wapas le jao",
    "wapas bhej",
    "cancel karo",
    "cancel kardo",
    "cancel karke wapas",
    "refused this order",
    "ऑर्डर नहीं किया",
    "ऑर्डर मैंने नहीं किया",
    "मैंने ऑर्डर नहीं किया",
    "ऑर्डर नहीं चाहिए",
    "पार्सल नहीं चाहिए",
    "डिलीवरी नहीं चाहिए",
    "यह नहीं चाहिए",
    "नहीं लेना",
    "वापस ले जाइए",
    "वापस ले जाओ",
    "वापस कर दीजिए",
    "वापस भेज",
    "कैंसल कर दो",
    "कैंसल",
    "वापस करना",
    "ऑर्डर रद्द",
    "रद्द करना",
    "रद्द करें",
    "रद्द करके वापस",
    "रद्द कर दें",
    "ஆர்டர் செய்யவில்லை",
    "ஆர்டர் வேண்டாம்",
    "பார்சல் வேண்டாம்",
    "திருப்பி அனுப்புங்கள்",
    "ரத்து செய்யவும்",
    "ரத்து செய்யுங்கள்",
)

_PREPAID_PHRASES = (
    "pay online",
    "online pay",
    "online payment",
    "upi",
    "payment link",
    "prepaid",
    "prepiad",
    "link bhej",
    "प्रीपेड",
    "ऑनलाइन भुगतान",
    "ऑनलाइन पे",
    "ऑनलाइन लिंक",
    "यूपीआई",
    "भुगतान",
    "पेमेंट लिंक",
    "ஆன்லைனில் செலுத்தலாமா",
    "ஆன்லைன",
    "ஆன்லைன்",
    "பணம் செலுத்த",
)

_ADDRESS_MARKERS = (
    "address",
    "फ्लैट",
    "रोड",
    "सेक्टर",
    "मुகவரி",
    "முகவரி",
    "ரோடு",
    "நகர்",
    "தெரு",
    "house no",
    "house ",
    "flat",
    "plot",
    "sector",
    "road",
    "street",
    "avenue",
    "marg",
    "floor",
    "apt",
    "apartment",
    "gali",
    "nagar",
    "colony",
    "landmark",
    "ke paas",
    "के पास",
    "அருகில்",
    "pincode",
    "pin code",
    "पिनकोड",
    "பின்கோடு",
)

_PATA_UNKNOWN_RE = re.compile(
    r"(?:\b(?:pata\s+nahi|nahi\s+pata|kya\s+pata|pata\s+chal|pata\s+lag)\b|पता\s*(?:नहीं|नही)|नहीं\s*पता|क्या\s*पता|कुछ\s*पता\s*नही?)",
    re.IGNORECASE,
)

_KEEP_OLD_ADDRESS_RE = re.compile(
    r"(?:\b(?:purana|old|same|existing)\s+(?:address|pata)\b[^,।]{0,18}\b(?:rehne\s+do|rhne\s+do|rakho|rakhna|fine|ok|keep|same)\b|\b(?:keep|retain)\s+(?:the\s+)?old\s+address\b|पुराना\s*पता\s*(?:ही\s*)?(?:रहने\s*दो|रखो))",
    re.IGNORECASE,
)

_LEADING_ADDR_PREFIX_RE = re.compile(
    r"^(?:"
    r"the address is wrong\.?\s*(?:it is|new address is)?|"
    r"address is wrong\.?\s*(?:it is)?|"
    r"(?:(?:please|pls)\s+)?(?:update|change|correct)\s+(?:my\s+|the\s+)?address\s+(?:to|as|is)\s*:?|"
    r"my address is|"
    r"full address\s*:?|"
    r"house no(?:\.| number)? is missing\.?|"
    r"address galat hai\.?|"
    r"pata galat hai\.?|"
    r"ghar ka number missing tha\.?|"
    r"mera address(?: hai)?|"
    r"nava? address|"
    r"naya pata|"
    r"pata badalna hai\.?|"
    r"पता बदलना है[।.]?|"
    r"पता गलत है[।.]?|"
    r"मेरा पता\s*:?|"
    r"नया पता\s*:?|"
    r"முகவரி தவறு[।.]?|"
    r"முகவரி மாற்றம்\s*:?|"
    r"புதிய முகவரி\s*:?|"
    r"என் முகவரி\s*:?"
    r")\s*",
    re.IGNORECASE,
)


@dataclass
class RuleMatch:
    """Structured output returned by Gate 1 deterministic Python rules."""

    intent: str
    payload: dict[str, Any] = field(default_factory=dict)
    validation_error: str | None = None
    suggested_date: str | None = None


def _normalize_for_match(text: str) -> str:
    norm, _ = normalize_confirmation_text(text)
    return norm


def nearest_valid_ist_date(target: date, today_ist: date) -> date:
    """Clamp target into today_ist..today_ist+3 and step forward/back off Sundays."""
    clamped = max(today_ist, min(target, today_ist + timedelta(days=3)))
    if clamped.weekday() != 6:
        return clamped
    for delta in (1, -1, 2, -2):
        candidate = clamped + timedelta(days=delta)
        if today_ist <= candidate <= today_ist + timedelta(days=3) and candidate.weekday() != 6:
            return candidate
    return today_ist


def _transliterate_indic_digits(text: str) -> str:
    """Convert Devanagari digits (०..९) into ASCII digits for time/date parsing."""
    return text.translate(str.maketrans("०१२३४५६७८९", "0123456789"))


@dataclass(frozen=True)
class TimeExtraction:
    """Structured local extraction of explicit clock time and inferred delivery slot."""

    slot: SlotType | None
    explicit_hour_24: int | None = None
    explicit_minute: int = 0
    exact_time_label: str | None = None
    is_ambiguous_hour: bool = False
    is_unsupported_time: bool = False
    is_contrastive_correction: bool = False
    is_alternative_choice: bool = False


def _is_unsupported_delivery_hour(hr24: int) -> bool:
    """Only daytime delivery windows (06:00 through 21:59) map cleanly to COD carrier slots."""
    return hr24 < 6 or hr24 >= 22


def _extract_single_time_match(
    lower: str,
    normalized: str,
    *,
    explicit_slot: SlotType | None,
    has_midnight_cue: bool,
    has_night_cue: bool,
    has_noon_cue: bool,
) -> TimeExtraction:
    """Parse a single clean clause (no multi-time connectors) into TimeExtraction."""
    m_ampm = re.search(r"(?<![A-Za-z0-9])([1-9]|1[0-2])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)\b", lower)
    if m_ampm:
        hr12 = int(m_ampm.group(1))
        mins_int = int(m_ampm.group(2) or 0)
        mins = m_ampm.group(2) or "00"
        mer = m_ampm.group(3).replace(".", "")
        hr24 = hr12 % 12 + (12 if mer == "pm" else 0)
        label = f"{hr12}:{mins} {mer.upper()}" if m_ampm.group(2) else f"{hr12} {mer.upper()}"
        if _is_unsupported_delivery_hour(hr24):
            return TimeExtraction(
                slot=None,
                explicit_hour_24=hr24,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
                is_unsupported_time=True,
            )
        inferred: SlotType = (
            "morning" if 6 <= hr24 < 12 else ("afternoon" if 12 <= hr24 < 16 else "evening")
        )
        return TimeExtraction(
            slot=explicit_slot or inferred,
            explicit_hour_24=hr24,
            explicit_minute=mins_int,
            exact_time_label=label,
            is_ambiguous_hour=False,
        )

    m_24 = re.search(
        r"(?<![A-Za-z0-9:])([01]?\d|2[0-3]):([0-5]\d)(?!\d|\s*(?:baje|bje|बजे|a\.?m\.?|p\.?m\.?))",
        lower,
    )
    if m_24:
        hr24 = int(m_24.group(1))
        mins = m_24.group(2)
        mins_int = int(mins)
        if has_midnight_cue:
            hr24 = 0
        elif has_night_cue:
            if hr24 == 12 or (1 <= hr24 <= 5) or (10 <= hr24 <= 11):
                hr24 = 0 if hr24 == 12 else (hr24 + 12 if 10 <= hr24 <= 11 else hr24)
            elif 7 <= hr24 <= 9:
                hr24 += 12
        elif explicit_slot in {"afternoon", "evening"} and 1 <= hr24 <= 11:
            hr24 += 12
        if _is_unsupported_delivery_hour(hr24):
            return TimeExtraction(
                slot=None,
                explicit_hour_24=hr24,
                explicit_minute=mins_int,
                exact_time_label=f"{hr24:02d}:{mins}",
                is_ambiguous_hour=False,
                is_unsupported_time=True,
            )
        inferred_24: SlotType = (
            "morning" if 6 <= hr24 < 12 else ("afternoon" if 12 <= hr24 < 16 else "evening")
        )
        return TimeExtraction(
            slot=explicit_slot or inferred_24,
            explicit_hour_24=hr24,
            explicit_minute=mins_int,
            exact_time_label=f"{hr24:02d}:{mins}",
            is_ambiguous_hour=False,
        )

    m_baje = re.search(r"(?<![A-Za-z0-9])([1-9]|1\d|2[0-3])(?::([0-5]\d))?\s*(?:baje|bje|बजे)(?!\w)", lower)
    m_indic_word_hr = (
        re.search(r"(?:நள்ளிரவு|நண்பகல்|மதியம்|காலை|மாலை|இரவு|रात|दोपहर|सुबह|शाम)\s*([1-9]|1\d|2[0-3])(?::([0-5]\d))?(?!\d)", normalized)
        if m_baje is None
        else None
    )
    m_hr = m_baje or m_indic_word_hr
    if m_hr:
        hr_raw = int(m_hr.group(1))
        mins_str = m_hr.group(2)
        mins_int = int(mins_str or 0)
        suffix = " baje" if m_baje else ""
        label = (f"{hr_raw}:{mins_str}{suffix}" if mins_str else f"{hr_raw}{suffix}").strip()

        if has_midnight_cue or (has_night_cue and (hr_raw == 12 or hr_raw >= 10 or 1 <= hr_raw <= 5)):
            hr24_night = 0 if hr_raw == 12 else (hr_raw + 12 if 10 <= hr_raw <= 11 else hr_raw)
            return TimeExtraction(
                slot=None,
                explicit_hour_24=hr24_night,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
                is_unsupported_time=True,
            )
        if has_night_cue and 7 <= hr_raw <= 9:
            return TimeExtraction(
                slot="evening",
                explicit_hour_24=hr_raw + 12,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
            )
        if explicit_slot is not None:
            hr24 = (hr_raw + 12) if (explicit_slot in {"afternoon", "evening"} and 1 <= hr_raw <= 11) else hr_raw
            if _is_unsupported_delivery_hour(hr24):
                return TimeExtraction(
                    slot=None,
                    explicit_hour_24=hr24,
                    explicit_minute=mins_int,
                    exact_time_label=label,
                    is_ambiguous_hour=False,
                    is_unsupported_time=True,
                )
            return TimeExtraction(
                slot=explicit_slot,
                explicit_hour_24=hr24,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
            )
        if 13 <= hr_raw <= 23:
            if _is_unsupported_delivery_hour(hr_raw):
                return TimeExtraction(
                    slot=None,
                    explicit_hour_24=hr_raw,
                    explicit_minute=mins_int,
                    exact_time_label=label,
                    is_ambiguous_hour=False,
                    is_unsupported_time=True,
                )
            inferred_baje: SlotType = "afternoon" if 13 <= hr_raw < 16 else "evening"
            return TimeExtraction(
                slot=inferred_baje,
                explicit_hour_24=hr_raw,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
            )
        if 10 <= hr_raw <= 11:
            return TimeExtraction(
                slot="morning",
                explicit_hour_24=hr_raw,
                explicit_minute=mins_int,
                exact_time_label=label,
                is_ambiguous_hour=False,
            )
        return TimeExtraction(
            slot=None,
            explicit_hour_24=None,
            explicit_minute=mins_int,
            exact_time_label=label,
            is_ambiguous_hour=True,
        )

    if has_midnight_cue:
        return TimeExtraction(
            slot=None,
            explicit_hour_24=0,
            explicit_minute=0,
            exact_time_label="12:00 AM",
            is_ambiguous_hour=False,
            is_unsupported_time=True,
        )

    if has_noon_cue and explicit_slot == "afternoon":
        return TimeExtraction(
            slot="afternoon",
            explicit_hour_24=12,
            explicit_minute=0,
            exact_time_label="12:00 PM",
            is_ambiguous_hour=False,
        )

    return TimeExtraction(slot=explicit_slot)


_ALL_CLOCK_SPAN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[1-9]|1[0-2])(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b"
    r"|(?<![A-Za-z0-9:])(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)"
    r"|(?<![A-Za-z0-9])(?:[1-9]|1\d|2[0-3])(?::[0-5]\d)?\s*(?:baje|bje|बजे)(?!\w)",
    re.IGNORECASE,
)


def extract_time_and_slot(text: str) -> TimeExtraction:
    """Extract slot & clock time using token boundaries, context, and multi-time contrastive/alternative logic."""
    normalized = _transliterate_indic_digits(text or "")
    lower = normalized.lower()

    has_midnight_cue = bool(
        re.search(r"\b(?:midnight|aadhi\s+raat|adhi\s+raat|late\s+night)\b", lower)
        or any(tok in normalized for tok in ("आधी रात", "मध्यरात्रि", "நள்ளிரவு"))
    )
    has_night_cue = bool(
        has_midnight_cue
        or re.search(r"\b(?:night|raat|rat|rath)\b", lower)
        or any(tok in normalized for tok in ("रात", "रात्रि", "இரவு"))
    )
    has_noon_cue = bool(
        re.search(r"\b(?:noon|midday)\b", lower)
        or any(tok in normalized for tok in ("मध्याह्न", "நண்பகல்"))
    )

    slot_spans: list[tuple[int, int, SlotType]] = []
    for slot_name, slot_rx in (
        ("morning", re.compile(r"\b(?:morning|mrng|morn|subah|subhe|subha|subh|savere|svere)\b|सुबह|सवेरे|காலை", re.IGNORECASE)),
        ("afternoon", re.compile(r"\b(?:afternoon|afternon|aftrnoon|aftrnon|dopahar|dopaher|dopher|dophar|dophr|noon|midday)\b|दोपहर|मध्याह्न|மதியம்|நண்பகல்", re.IGNORECASE)),
        (
            "evening",
            re.compile(
                r"\b(?:evening|evning|evenig|evng|shaam|sham|shaamko|samko)\b"
                r"|\b(?:office\s+ke\s+baad|after\s+office)\b"
                r"|\b(?:(?:aaj|aj|kal|kl|parso|prso|sun|sunday|mon|monday|tue|tuesday|wed|wednesday|thu|thursday|fri|friday|sat|saturday)\s+(?:ko\s+)?(?:sam|saam|sm))\b"
                r"|\b(?:sam|saam|sm)\s+(?:ko|me|mein|m|\d{1,2})\b"
                r"|शाम|सांझ|ऑफिस के बाद|மாலை",
                re.IGNORECASE,
            ),
        ),
    ):
        for m_s in slot_rx.finditer(normalized):
            slot_spans.append((m_s.start(), m_s.end(), slot_name))
    if re.search(r"\bafter\s+work\b", lower) and not re.search(r"\bhold\b", lower):
        m_aw = re.search(r"\bafter\s+work\b", lower)
        if m_aw:
            slot_spans.append((m_aw.start(), m_aw.end(), "evening"))
    m_bj_sam = re.search(r"\d{1,2}(?::\d{2})?\s*(?:baje|bje|बजे)\s*(?:sam|saam)\b", lower)
    if m_bj_sam:
        slot_spans.append((m_bj_sam.start(), m_bj_sam.end(), "evening"))

    slot_spans.sort(key=lambda it: it[0])
    explicit_slot: SlotType | None = None
    contrast_corrected_slot = False
    if len(slot_spans) >= 2 and len({it[2] for it in slot_spans}) >= 2:
        sp1_s, sp1_e, sp1_slot = slot_spans[0]
        sp2_s, _, sp2_slot = slot_spans[-1]
        between_slots = lower[sp1_e:sp2_s]
        if re.search(r"\b(?:or|ya|either)\b|/|या|அல்லது", between_slots) and not re.search(
            r"\b(?:nahi|nahin|mat|not|wrong|cancel|instead|rather|actually|make\s+it|change\s+to|try)\b|नहीं|मत|வேண்டாம்",
            between_slots,
        ):
            return TimeExtraction(
                slot=None,
                explicit_hour_24=None,
                explicit_minute=0,
                exact_time_label=None,
                is_ambiguous_hour=True,
                is_unsupported_time=False,
                is_alternative_choice=True,
            )
        if (
            re.search(
                r"\b(?:nahi|nahin|mat|not|wrong|cancel|instead|rather|actually|make\s+it|change\s+to|try)\b|नहीं|मत|வேண்டாம்",
                lower,
            )
            and sp1_slot != sp2_slot
        ):
            explicit_slot = sp2_slot
            contrast_corrected_slot = True
        else:
            explicit_slot = slot_spans[0][2]
    elif slot_spans:
        explicit_slot = slot_spans[0][2]

    contrast_slot = re.search(
        r"(?:"
        r"\b(?:morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b[^,।]{0,12}\b(?:nahi|nahin|mat|not)\b[^,।]{0,12}\b(morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b|"
        r"(?:सुबह|दोपहर|शाम)[^,।]{0,12}(?:नहीं|मत)[^,।]{0,12}(सुबह|दोपहर|शाम)|"
        r"(?:காலை|மதியம்|மாலை)[^,।]{0,14}(?:இல்லை|வேண்டாம்)[^,।]{0,14}(காலை|மதியம்|மாலை)"
        r")",
        normalized,
        re.IGNORECASE,
    )
    if contrast_slot:
        target_tok = (contrast_slot.group(1) or contrast_slot.group(2) or contrast_slot.group(3) or "").lower()
        if target_tok in {"morning", "subah", "subhe", "subha", "सुबह", "காலை"}:
            explicit_slot = "morning"
        elif target_tok in {"afternoon", "dopahar", "dopher", "दोपहर", "மதியம்"}:
            explicit_slot = "afternoon"
        else:
            explicit_slot = "evening"
    contrast_slot = bool(contrast_slot) or contrast_corrected_slot

    # Detect multiple clock expressions (e.g. "kal 9 am nahi 6 pm", "kal 7 pm nahi 9 am", "tomorrow 9 am or 6 pm")
    spans = list(_ALL_CLOCK_SPAN_RE.finditer(lower))
    if len(spans) >= 2:
        first_sp, second_sp = spans[0], spans[-1]
        between = lower[first_sp.end() : second_sp.start()]
        if re.search(r"\b(?:nahi|nahin|mat|not|instead|rather|actually|balki|baliki)\b|नहीं|मत|வேண்டாம்", between):
            chosen_slice_l = lower[second_sp.start() :]
            chosen_slice_n = normalized[second_sp.start() :]
            picked = _extract_single_time_match(
                chosen_slice_l,
                chosen_slice_n,
                explicit_slot=None,
                has_midnight_cue=bool(re.search(r"\bmidnight\b", chosen_slice_l)),
                has_night_cue=bool(re.search(r"\b(?:night|raat|rat)\b|रात|रात्रि|இரவு", chosen_slice_l)),
                has_noon_cue=bool(re.search(r"\b(?:noon|midday)\b|मध्याह्न|நண்பகல்", chosen_slice_l)),
            )
            return TimeExtraction(
                slot=picked.slot,
                explicit_hour_24=picked.explicit_hour_24,
                explicit_minute=picked.explicit_minute,
                exact_time_label=picked.exact_time_label,
                is_ambiguous_hour=picked.is_ambiguous_hour,
                is_unsupported_time=picked.is_unsupported_time,
                is_contrastive_correction=True,
                is_alternative_choice=False,
            )
        if re.search(r"\b(?:or|ya|either)\b|/|या|அல்லது", between):
            t1 = _extract_single_time_match(first_sp.group(0), first_sp.group(0), explicit_slot=None, has_midnight_cue=False, has_night_cue=False, has_noon_cue=False)
            t2 = _extract_single_time_match(second_sp.group(0), second_sp.group(0), explicit_slot=None, has_midnight_cue=False, has_night_cue=False, has_noon_cue=False)
            return TimeExtraction(
                slot=None,
                explicit_hour_24=None,
                explicit_minute=0,
                exact_time_label=f"{t1.exact_time_label or first_sp.group(0)} / {t2.exact_time_label or second_sp.group(0)}",
                is_ambiguous_hour=True,
                is_unsupported_time=False,
                is_alternative_choice=True,
            )

    res = _extract_single_time_match(
        lower,
        normalized,
        explicit_slot=explicit_slot,
        has_midnight_cue=has_midnight_cue,
        has_night_cue=has_night_cue,
        has_noon_cue=has_noon_cue,
    )
    if contrast_slot:
        return TimeExtraction(
            slot=res.slot,
            explicit_hour_24=res.explicit_hour_24,
            explicit_minute=res.explicit_minute,
            exact_time_label=res.exact_time_label,
            is_ambiguous_hour=res.is_ambiguous_hour,
            is_unsupported_time=res.is_unsupported_time,
            is_contrastive_correction=True,
            is_alternative_choice=res.is_alternative_choice,
        )
    return res


def _extract_slot(text: str) -> SlotType | None:
    return extract_time_and_slot(text).slot


_WEEKDAY_ALIASES: tuple[tuple[int, re.Pattern[str]], ...] = (
    (0, re.compile(r"(?:\b(?:monday|mon|somvar|somwar)\b|सोमवार|திங்கள்(?:கிழமை)?)", re.IGNORECASE)),
    (1, re.compile(r"(?:\b(?:tuesday|tue|tues|mangalvar|mangalwar)\b|मंगलवार|செவ்வாய்(?:க்கிழமை)?)", re.IGNORECASE)),
    (2, re.compile(r"(?:\b(?:wednesday|wed|budhvar|budhwar)\b|बुधवार|புதன்(?:கிழமை)?)", re.IGNORECASE)),
    (3, re.compile(r"(?:\b(?:thursday|thu|thur|thurs|guruvar|brihaspativar)\b|गुरुवार|வியாழன்(?:கிழமை)?)", re.IGNORECASE)),
    (4, re.compile(r"(?:\b(?:friday|fri|shukravar|shukrawar)\b|शुक्रवार|வெள்ளி(?:க்கிழமை)?)", re.IGNORECASE)),
    (5, re.compile(r"(?:\b(?:saturday|sat|shanivar|shaniwar)\b|शनिवार|சனி(?:க்கிழமை)?)", re.IGNORECASE)),
    (6, re.compile(r"(?:\b(?:sunday|sun(?!\s+(?:yaar|bhai|bhaiya|bro|dost|zara|meri)\b)|ravivar|raviwar)\b|रविवार|ஞாயிறு)", re.IGNORECASE)),
)

_MONTH_MAP = {
    "jan": 1, "january": 1, "जनवरी": 1, "feb": 2, "february": 2, "फरवरी": 2, "mar": 3, "march": 3, "मार्च": 3,
    "apr": 4, "april": 4, "अप्रैल": 4, "may": 5, "मई": 5, "jun": 6, "june": 6, "जून": 6, "jul": 7, "july": 7, "जुलाई": 7,
    "aug": 8, "august": 8, "अगस्त": 8, "sep": 9, "sept": 9, "september": 9, "सितम्बर": 9, "सितंबर": 9,
    "oct": 10, "october": 10, "अक्टूबर": 10, "nov": 11, "november": 11, "नवम्बर": 11, "नवंबर": 11,
    "dec": 12, "december": 12, "दिसम्बर": 12, "दिसंबर": 12,
}


def _extract_date_resolution(text: str, today_ist: date) -> tuple[date | None, bool, bool, bool, bool]:
    """Return (requested_date, explicit_sunday_or_oob, invalid_calendar_date, is_contrastive_day, is_alternative_dates)."""
    normalized = _transliterate_indic_digits(text or "")
    lower = normalized.lower()

    iso_match = re.search(r"(?<![A-Za-z0-9-])(\d{4})-(\d{2})-(\d{2})(?![A-Za-z0-9-])", normalized)
    if iso_match:
        try:
            d = date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
            return d, (d.weekday() == 6 or d < today_ist or d > today_ist + timedelta(days=3)), False, False, False
        except ValueError:
            return None, False, True, False, False

    dmy_match = re.search(r"(?<![A-Za-z0-9])(\d{1,2})[/-](\d{1,2})[/-](20\d{2})(?![A-Za-z0-9])", normalized)
    if dmy_match:
        try:
            d = date(int(dmy_match.group(3)), int(dmy_match.group(2)), int(dmy_match.group(1)))
            return d, (d.weekday() == 6 or d < today_ist or d > today_ist + timedelta(days=3)), False, False, False
        except ValueError:
            return None, False, True, False, False

    dm_match = re.search(
        r"(?:\b(\d{1,2})\s+(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\b"
        r"|\b(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\s+(\d{1,2})\b"
        r"|(\d{1,2})\s+(जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितम्बर|सितंबर|अक्टूबर|नवम्बर|नवंबर|दिसम्बर|दिसंबर))",
        lower,
    )
    if dm_match:
        if dm_match.group(1) and dm_match.group(2):
            day_num = int(dm_match.group(1))
            month_num = _MONTH_MAP[dm_match.group(2)]
        elif dm_match.group(3) and dm_match.group(4):
            month_num = _MONTH_MAP[dm_match.group(3)]
            day_num = int(dm_match.group(4))
        else:
            day_num = int(dm_match.group(5))
            month_num = _MONTH_MAP[dm_match.group(6)]
        yr = today_ist.year
        if month_num == 1 and today_ist.month == 12:
            yr += 1
        try:
            d = date(yr, month_num, day_num)
            return d, (d.weekday() == 6 or d < today_ist or d > today_ist + timedelta(days=3)), False, False, False
        except ValueError:
            return None, False, True, False, False

    m_tarikh = re.search(r"\b(\d{1,2})\s*(?:tarikh|tareekh|तारीख)\b", lower)
    if m_tarikh:
        day_num = int(m_tarikh.group(1))
        yr, mo = today_ist.year, today_ist.month
        if day_num < today_ist.day:
            mo = 1 if mo == 12 else mo + 1
            if mo == 1:
                yr += 1
        try:
            d = date(yr, mo, day_num)
            return d, (d.weekday() == 6 or d < today_ist or d > today_ist + timedelta(days=3)), False, False, False
        except ValueError:
            return None, False, True, False, False

    m_cday = re.search(
        r"\b(?:aaj|aj|today|kal|kl|tomorrow)\b[^,।]{0,14}\b(?:nahi|nahin|mat|not)\b[^,।]{0,14}\b(kal|kl|tomorrow|parso|prso|parson|day\s+after(?:\s+tomorrow)?)\b",
        lower,
    )
    if m_cday:
        tok = m_cday.group(1)
        if tok in {"kal", "kl", "tomorrow"}:
            return today_ist + timedelta(days=1), False, False, True, False
        return today_ist + timedelta(days=2), False, False, True, False

    # Scan multi-date / weekday contrastive & alternative spans BEFORE single-keyword checks!
    date_spans: list[tuple[int, int, date, bool]] = []
    for target_wd, rx in _WEEKDAY_ALIASES:
        for m_wd in rx.finditer(normalized):
            days_until = (target_wd - today_ist.weekday()) % 7
            if days_until == 0 and re.search(r"\bnext\b", lower[max(0, m_wd.start() - 6) : m_wd.start()]):
                days_until = 7
            cand = today_ist + timedelta(days=days_until)
            date_spans.append((m_wd.start(), m_wd.end(), cand, cand.weekday() == 6 or cand > today_ist + timedelta(days=3)))

    for pat_rel, delta_days in (
        (r"\b(?:day\s+after\s+tomorrow|day\s+after|parso|prso|parson)\b|परसों|நாளை மறுநாள்", 2),
        (r"\b(?:tomorrow|tommorow|tomoro|tmmrw|tmrw|tmr|tomorow|kal|kl)\b|कल|நாளை", 1),
        (r"\b(?:today|tdy|aaj|aj)\b|आज|இன்று", 0),
    ):
        for m_rel in re.finditer(pat_rel, normalized, re.IGNORECASE):
            if any(s0 <= m_rel.start() < e0 or s0 < m_rel.end() <= e0 for s0, e0, _, _ in date_spans):
                continue
            cand = today_ist + timedelta(days=delta_days)
            date_spans.append((m_rel.start(), m_rel.end(), cand, cand.weekday() == 6))

    date_spans.sort(key=lambda item: item[0])
    if len(date_spans) >= 2:
        d1_s, d1_e, d1_val, _ = date_spans[0]
        d2_s, _, d2_val, d2_inv = date_spans[-1]
        between = lower[d1_e:d2_s]
        before_first = lower[:d1_s]
        if re.search(r"\b(?:nahi|nahin|mat|not|instead|rather|actually|balki|ki\s+jagah)\b|नहीं|मत|வேண்டாம்", between):
            return d2_val, d2_inv, False, True, False
        if d1_val != d2_val and re.search(r"\b(?:do\s+not|don't|dont|not|mat|nahi)\b|नहीं|मत|வேண்டாம்", before_first) and not re.search(r"\b(?:do\s+not|don't|dont|not|mat|nahi)\b|नहीं|मत|வேண்டாம்", lower[d2_s:]):
            return d2_val, d2_inv, False, True, False
        if re.search(r"\b(?:or|ya|either)\b|/|या|அல்லது", between) and d1_val != d2_val:
            return None, False, False, False, True

    if re.search(r"\b(?:yesterday|yday|pichle\s+din)\b", lower):
        return today_ist - timedelta(days=1), True, False, False, False

    if re.search(r"\b(?:day\s+after\s+tomorrow|day\s+after|parso|prso|parson)\b", lower) or any(
        tok in normalized for tok in ("परसों", "நாளை மறுநாள்")
    ):
        cand = today_ist + timedelta(days=2)
        return cand, (cand.weekday() == 6), False, False, False

    if re.search(r"\b(?:tomorrow|tommorow|tomoro|tmmrw|tmrw|tmr|tomorow|kal|kl)\b", lower) or any(
        tok in normalized for tok in ("कल", "நாளை")
    ):
        cand = today_ist + timedelta(days=1)
        return cand, (cand.weekday() == 6), False, False, False

    if re.search(r"\b(?:today|tdy|aaj|aj)\b", lower) or any(
        tok in normalized for tok in ("आज", "இன்று")
    ):
        cand = today_ist
        return cand, (cand.weekday() == 6), False, False, False

    if re.search(r"\bin\s+3\s+days\b|\b3\s+din\b", lower):
        cand = today_ist + timedelta(days=3)
        return cand, (cand.weekday() == 6), False, False, False

    if re.search(r"\b(?:next\s+week|agle\s+hafte)\b", lower):
        return today_ist + timedelta(days=7), True, False, False, False

    for target_wd, rx in _WEEKDAY_ALIASES:
        if rx.search(normalized):
            days_until = (target_wd - today_ist.weekday()) % 7
            if days_until == 0 and re.search(r"\bnext\b", lower):
                days_until = 7
            cand = today_ist + timedelta(days=days_until)
            is_invalid = cand.weekday() == 6 or cand > today_ist + timedelta(days=3)
            return cand, is_invalid, False, False, False

    return None, False, False, False, False


def extract_date_context(text: str, today_ist: date) -> tuple[date | None, bool, bool]:
    """Return (requested_date, explicit_sunday_or_oob, invalid_calendar_date)."""
    d, invalid, inv_cal, _, _ = _extract_date_resolution(text, today_ist)
    return d, invalid, inv_cal


def _extract_day_offset_or_date(text: str, today_ist: date) -> tuple[date | None, bool]:
    """Return (requested_date, explicit_sunday_or_oob)."""
    d, invalid, _ = extract_date_context(text, today_ist)
    return d, invalid


def _extract_structured_address(text: str, default_city: str | None) -> dict[str, str]:
    """Extract line1, landmark, city, and pincode locally without any LLM."""
    working = text.strip()
    pincode = ""
    pin_matches = _PINCODE_TOKEN_RE.findall(working)
    if pin_matches:
        pincode = pin_matches[-1]
        working = re.sub(
            rf"(?:,?\s*(?:pincode|pin code|pin|पिनकोड|பின்கோடு)\s*(?:is|hai|:)?\s*)?\b{re.escape(pincode)}\b",
            "",
            working,
            count=1,
            flags=re.IGNORECASE,
        )

    working = _LEADING_ADDR_PREFIX_RE.sub("", working).strip(" ,.-।")

    city = (default_city or "").strip()
    # Separate a final city only after an identifiable landmark, or an explicit city label.
    prefix, comma, tail = working.rpartition(",")
    label = re.match(r"^\s*city\s*[:=]\s*", tail, re.IGNORECASE)
    candidate = (tail[label.end():] if label else tail).strip()
    has_landmark = re.search(r"\b(?:near|landmark|opposite|opp)\b\s*.+|(?:ke paas|के पास|அருகில்)$", prefix, re.I)
    if pincode and comma and (label or has_landmark) and re.fullmatch(r"[^\W\d_]+(?:[ -][^\W\d_]+){0,3}", candidate):
        city = candidate
        working = prefix.strip(" ,.-।")

    landmark = ""
    # Pattern A: "<before> near/landmark/opp <landmark_text>"
    after_lm = re.search(
        r"(?:,?\s*(?:near|landmark\s*(?:is|:)?|opposite|opp\.?)\s+)([^,।]+)",
        working,
        re.IGNORECASE,
    )
    # Pattern B: "<before>, <landmark_text> ke paas / के पास / அருகில்"
    # Note: Tamil "அருகில்" ends with virama combining mark (\u0BCD), so \b fails; use explicit boundary lookahead.
    before_lm = re.search(
        r"(?:,\s*)?([^,।]+?)\s*(?:ke paas|के पास|அருகில்)(?=\s|,|$|[।.])",
        working,
        re.IGNORECASE,
    )

    if after_lm:
        landmark = after_lm.group(1).strip(" ,.-।")
        working = (working[: after_lm.start()] + working[after_lm.end() :]).strip(" ,.-।")
    elif before_lm:
        candidate_full = before_lm.group(1).strip(" ,.-।")
        suffix = working[before_lm.end() :]
        prefix_before = working[: before_lm.start()].strip(" ,.-।")
        if "," in working[: before_lm.end()] or prefix_before:
            landmark = candidate_full
            working = (prefix_before + " " + suffix).strip(" ,.-।")
        else:
            # Without a comma separator, keep the street/house number part in line1 and only
            # pull the trailing 1-2 noun words immediately before के पास / அருகில் as landmark.
            toks = candidate_full.split()
            if len(toks) >= 3:
                landmark = toks[-1]
                working = (" ".join(toks[:-1]) + " " + suffix).strip(" ,.-।")
            else:
                landmark = candidate_full
                working = suffix.strip(" ,.-।")

    line1 = re.sub(r"\s{2,}", " ", working).strip(" ,.-।")
    line1_norm = normalize_customer_text(line1).normalized_text
    if (
        re.fullmatch(
            r"(?:(?:only|just|sirf|keval|केवल)\s+)*(?:please\s+|pls\s+|plz\s+)?(?:(?:my|new|wrong|the)\s+)*(?:address\s+change|change\s+(?:my\s+)?address|update\s+(?:my\s+)?address|new\s+address|address\s+is\s+wrong|naya\s+address|naya\s+pata|pata\s+change|address|முகவரி\s*மாற்றம்|முகவரி|पता\s*बदल(?:ना\s*है|ें)?|नया\s*पता)(?:\s+(?:only|just|sirf|hai|है|please|pls|plz|karna\s+hai))?",
            line1,
            re.IGNORECASE,
        )
        or re.fullmatch(
            r"(?:(?:only|just|sirf|keval|केवल)\s+)*(?:please\s+|pls\s+|plz\s+)?(?:(?:my|new|wrong|the)\s+)*(?:address\s+change|change\s+(?:my\s+)?address|update\s+(?:my\s+)?address|new\s+address|address\s+is\s+wrong|naya\s+address|naya\s+pata|pata\s+change|address|address\s+karna\s+hai)(?:\s+(?:only|just|sirf|hai|please|karna\s+hai))?",
            line1_norm,
            re.IGNORECASE,
        )
        or re.fullmatch(r"(?:only|just|sirf|hai|है|pata|address|please|change|update|karna)", line1_norm, re.IGNORECASE)
    ):
        line1 = ""
    if re.search(r"\bwithout\s+pincode\b|\bbina\s+pincode\b", line1_norm, re.IGNORECASE) and not pincode:
        line1 = ""
    return {
        "line1": line1,
        "landmark": landmark,
        "city": city,
        "pincode": pincode,
    }


def run_rules_engine(
    text: str,
    *,
    state: str,
    pending_action: str | None = None,
    pending_payload: dict[str, Any] | None = None,
    default_city: str | None = None,
    today_ist: date | None = None,
) -> RuleMatch | None:
    """Apply Gate 1 deterministic rules based on conversation context and message text."""
    reference_today = today_ist or datetime.now(IST_TZ).date()
    raw_text = text or ""
    sem = analyze_customer_semantics(
        raw_text,
        language=detect_language(raw_text, fallback="en"),
        state=state,
    )
    match_text = sem.normalized.normalized_text or raw_text
    norm = _normalize_for_match(match_text)
    lower = match_text.strip().lower()
    raw_lower = raw_text.strip().lower()

    # Context 1: Awaiting a corrected 6-digit pincode after rejecting a bad/unserviceable one.
    if state == "awaiting_pincode" and pending_payload:
        pin_tokens = _PINCODE_TOKEN_RE.findall(raw_text)
        if pin_tokens:
            street_only_markers = (
                "house no", "flat", "plot", "sector", "road", "street", "lane", "avenue",
                "marg", "floor", "apt", "apartment", "gali", "nagar", "colony", "near", "landmark",
                "ke paas", "के पास", "அருகில்",
            )
            has_new_street = any(m in raw_lower or m in raw_text for m in street_only_markers)
            if has_new_street or not str(pending_payload.get("line1") or "").strip():
                addr = _extract_structured_address(raw_text, default_city)
                addr["pincode"] = pin_tokens[-1]
                return RuleMatch(intent="address_update", payload=addr)
            merged = dict(pending_payload)
            merged["pincode"] = pin_tokens[-1]
            return RuleMatch(intent="address_update", payload=merged)

    # Extract explicit intents cleanly on safe entity-preserving normalized text.
    time_info = extract_time_and_slot(match_text)
    slot = time_info.slot
    req_date, explicit_invalid_day, invalid_calendar_date, is_contrast_date_ext, is_alt_dates = _extract_date_resolution(match_text, reference_today)
    has_contrastive_day = bool(_CONTRASTIVE_DAY_CORRECTION_RE.search(match_text)) or is_contrast_date_ext
    has_contrastive_slot = bool(_CONTRASTIVE_SLOT_CORRECTION_RE.search(match_text)) or time_info.is_contrastive_correction
    # Check clause-level delivery negation: if multi-clause ends with an un-negated date/slot clause
    # while earlier clauses only negated cancel/prepaid/address/agent/opt-out/other-day, do not block!
    clauses = [c.strip() for c in re.split(r"[,;।]+|\.(?!\d)|\b(?:but|however|instead|lekin|magar)\b|लेकिन|मगर", match_text, flags=re.IGNORECASE) if c and c.strip()]
    if len(clauses) >= 2 and (req_date is not None or slot is not None):
        last_clause = clauses[-1]
        last_d, _, _, _, _ = _extract_date_resolution(last_clause, reference_today)
        last_t = extract_time_and_slot(last_clause)
        if (last_d is not None or last_t.slot is not None) and not _DELIVERY_NEGATION_RE.search(last_clause):
            has_negated_delivery = False
        elif (has_contrastive_day or has_contrastive_slot) and not _DELIVERY_NEGATION_RE.search(last_clause):
            has_negated_delivery = False
        else:
            has_negated_delivery = bool(_DELIVERY_NEGATION_RE.search(match_text)) and not has_contrastive_day and not has_contrastive_slot
    else:
        has_negated_delivery = bool(_DELIVERY_NEGATION_RE.search(match_text)) and not has_contrastive_day and not has_contrastive_slot
        # Even without comma/conjunction punctuation, an out-of-home-today remark immediately
        # followed by a positive un-negated future day ("abhi ghar pe ni hu kal ana" / "Monday subah aana") reschedules cleanly.
        if (
            has_negated_delivery
            and req_date is not None
            and req_date > reference_today
            and re.search(r"\b(?:abhi\s+)?(?:ghar\s+(?:pe|par)\s+nahi|not\s+(?:at\s+)?home)\b", lower)
            and not re.search(
                r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|kal|parso|tomorrow)\b[^,।;.]{0,18}\b(?:mat|nahi|nahin|not|ghar\s+(?:pe|par)\s+nahi|not\s+(?:at\s+)?home)\b",
                lower,
            )
            and (
                bool(re.search(r"\b(?:abhi|aaj|today|right\s+now)\b", lower))
                or not re.search(
                    r"\b(?:ghar\s+(?:pe|par)\s+nahi(?:\s+(?:hu|hoon|hun|rahoonga|rahu))?|not\s+(?:at\s+)?home|available\s+nahi)\s+(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|kal|parso|tomorrow)\b",
                    lower,
                )
            )
        ):
            has_negated_delivery = False
    has_ambiguity = bool(_AMBIGUOUS_DELIVERY_RE.search(match_text)) or is_alt_dates
    if time_info.is_alternative_choice:
        return RuleMatch(intent="clarify")
    if is_alt_dates:
        return RuleMatch(intent="clarify")
    has_negated_cancel = bool(_NEGATED_CANCEL_RE.search(match_text))

    # Re-evaluate targeted semantic interpretation now that explicit date/slot & negation context are known.
    sem = analyze_customer_semantics(
        raw_text,
        language=sem.language,
        state=state,
        has_explicit_date_or_slot=(req_date is not None or slot is not None),
        has_negated_cancel=has_negated_cancel,
    )

    if sem.referenced_object == "previous_request":
        if state == "awaiting_confirmation" and pending_action:
            return RuleMatch(intent="reject_pending")
        return RuleMatch(intent="clarify", payload={"clarify_type": sem.targeted_clarify_type or "schedule_deferral"})

    if _CANCEL_INFO_QUERY_RE.search(match_text) and not has_negated_cancel:
        return RuleMatch(intent="clarify", payload={"clarify_type": "cancellation_info"})

    if sem.targeted_clarify_type == "cancel_or_schedule":
        return RuleMatch(intent="clarify", payload={"clarify_type": "cancel_or_schedule"})

    if "attempt_cancellation_targeted_schedule" in sem.reason_codes:
        return RuleMatch(intent="clarify", payload={"clarify_type": "schedule_deferral"})

    has_explicit_rto = bool(_EXPLICIT_RTO_VERB_RE.search(match_text)) and not has_negated_cancel
    has_rto = (
        (not has_negated_cancel)
        and (not (has_contrastive_day and not has_explicit_rto))
        and (sem.referenced_object != "previous_request")
        and (not (sem.referenced_object == "schedule" and "attempt" in lower))
        and (
            any(phrase in lower or phrase in raw_text for phrase in _RTO_PHRASES)
            or bool(re.search(r"(?:ऑर्डर|आर्डर|पार्सल)(?: को)? रद्द कर (?:दीजिए|दीजिये|दो|दें)", raw_text))
            or bool(_POSITIVE_OBJECT_RTO_RE.search(match_text))
            or bool(_OBJECT_SHIPMENT_REFUSAL_RE.search(match_text))
        )
    )
    has_negated_prepaid = bool(
        re.search(
            r"\b(?:do\s+not|don't|dont|not|stop)\b(?:\s+\w+){0,5}\s+\b(?:pay\s+online|online\s+pay\w*|prepaid|payment\s+link|upi)\b"
            r"|\bno\b(?:\s+(?!send\b|give\b|share\b|bhej\w*\b|switch\b)\w+){0,5}\s+\b(?:pay\s+online|online\s+pay\w*|prepaid|payment\s+link|upi)\b"
            r"|\b(?:prepaid|online\s*pay\w*|payment|upi)\b[^,।;.]{0,30}\b(?:nahi|nahin|mat|not)\b"
            r"|\b(?:no|not|nahi|nahin|mat)\s+(?:prepaid|online\s+pay\w*|payment|upi)\b"
            r"|(?:प्रीपेड|ऑनलाइन\s*(?:पे|पेमेंट|भुगतान)|पेमेंट\s*लिंक)[^,।;.]{0,20}(?:नहीं|मत)"
            r"|(?:ஆன்லைன|பணம்)[^,।;.]{0,30}(?:வேண்டாம்|விருப்பமில்லை)",
            lower,
        )
    )
    has_prepaid = (not has_negated_prepaid) and any(
        phrase in lower or phrase in raw_text for phrase in _PREPAID_PHRASES
    )
    has_negated_address = bool(
        re.search(
            r"\b(?:do\s+not|don't|dont|not|no|stop)\b(?:\s+\w+){0,5}\s+\b(?:wrong\s+)?(?:delivery\s+)?(?:address|pata)\b"
            r"|\b(?:wrong|incorrect|old|galat)\s+(?:delivery\s+)?(?:address|pata)\b"
            r"|\b(?:address|pata)\b[^,।;.]{0,16}\b(?:nahi|nahin|mat|not)\b"
            r"|\b(?:no|not|nahi|nahin|mat)\s+(?:address|pata)\b"
            r"|(?:पता)[^,।;.]{0,18}(?:नहीं|मत)"
            r"|(?:முகவரி)[^,।;.]{0,18}(?:வேண்டாம்|இல்லை)",
            lower,
        )
    )
    has_six_digit_pin = bool(re.search(r"(?<!\d)[1-9]\d{5}(?!\d)", norm))
    has_structured_pin_address = (
        has_six_digit_pin
        and not has_negated_address
        and not has_rto
        and not has_prepaid
        and req_date is None
        and slot is None
        and time_info.exact_time_label is None
        and len([w for w in norm.split() if not re.fullmatch(r"\d{6}", w)]) >= 3
        and ("," in raw_text or bool(re.search(r"\b\d{1,4}[A-Za-z]?\b", re.sub(r"(?<!\d)\d{6}(?!\d)", "", norm))))
    )
    has_addr_marker = (
        any(marker in lower or marker in raw_text for marker in _ADDRESS_MARKERS)
        or bool(re.search(r"\b(?:st|rd|blk|chawk|chowk|bldg|society)\b", lower))
        or (bool(re.search(r"\bpata\b", lower)) and not _PATA_UNKNOWN_RE.search(lower))
        or (bool(re.search(r"(?<![\w\u0900-\u097F])पता(?![\w\u0900-\u097F])", raw_text)) and not _PATA_UNKNOWN_RE.search(raw_text))
        or has_structured_pin_address
    )
    if (has_negated_address and not has_six_digit_pin) or _KEEP_OLD_ADDRESS_RE.search(match_text):
        has_addr_marker = False
        if _KEEP_OLD_ADDRESS_RE.search(match_text) and pending_action == "address_update":
            return RuleMatch(intent="request_new_schedule")

    if invalid_calendar_date:
        return RuleMatch(intent="invalid_calendar_date")

    def _build_reattempt_match(
        target_date: date,
        resolved_slot: SlotType | None,
        *,
        date_explicit: bool,
    ) -> RuleMatch:
        """Build normalized reattempt or unsupported-time RuleMatch uniformly for initial & corrected turns."""
        if time_info.is_unsupported_time:
            try:
                valid_d = validate_ist_reattempt_date(target_date, today_ist=reference_today)
                date_str: str | None = valid_d.isoformat()
            except ValueError:
                date_str = None
            return RuleMatch(
                intent="unsupported_time",
                payload={
                    "date": date_str,
                    "exact_time": time_info.exact_time_label,
                    "explicit_hour_24": time_info.explicit_hour_24,
                    "explicit_minute": time_info.explicit_minute,
                    "date_explicitly_provided": date_explicit,
                },
            )
        effective_slot = None if time_info.is_ambiguous_hour else resolved_slot
        try:
            valid_date = validate_ist_reattempt_date(target_date, today_ist=reference_today)
            return RuleMatch(
                intent="reattempt",
                payload={
                    "date": valid_date.isoformat(),
                    "slot": effective_slot,
                    "exact_time": time_info.exact_time_label,
                    "explicit_hour_24": time_info.explicit_hour_24,
                    "explicit_minute": time_info.explicit_minute,
                    "ambiguous_hour": time_info.is_ambiguous_hour,
                    "date_explicitly_provided": date_explicit,
                },
            )
        except ValueError as exc:
            suggested = nearest_valid_ist_date(target_date, reference_today)
            return RuleMatch(
                intent="reattempt",
                payload={
                    "date": suggested.isoformat(),
                    "slot": effective_slot or "morning",
                    "requested_date": target_date.isoformat(),
                    "requested_is_sunday": target_date.weekday() == 6,
                    "exact_time": time_info.exact_time_label,
                    "explicit_hour_24": time_info.explicit_hour_24,
                    "explicit_minute": time_info.explicit_minute,
                    "ambiguous_hour": time_info.is_ambiguous_hour,
                    "date_explicitly_provided": date_explicit,
                },
                validation_error=str(exc) if not explicit_invalid_day else "sunday_or_out_of_range",
                suggested_date=suggested.isoformat(),
            )

    if time_info.is_unsupported_time and not has_rto and not has_prepaid and not has_addr_marker:
        fallback_date = (
            date.fromisoformat(str(pending_payload["date"]))
            if state in {"awaiting_slot", "awaiting_confirmation"} and pending_payload and pending_payload.get("date")
            else nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
        )
        return _build_reattempt_match(
            req_date or fallback_date,
            None,
            date_explicit=(req_date is not None or state in {"awaiting_slot", "awaiting_confirmation"}),
        )

    # Context 2: Contextual confirmation / negation / correction / clarification while awaiting_confirmation.
    # Evaluated BEFORE generic negation/ambiguity/intent rules so contextual pending state is preserved.
    if state == "awaiting_confirmation" and pending_action:
        decision = classify_confirmation_reply(
            match_text,
            pending_action=pending_action,
            pending_payload=pending_payload,
            extracted_slot=slot,
            extracted_date=req_date,
            has_explicit_rto=has_explicit_rto,
            has_rto=has_rto,
            has_prepaid=has_prepaid,
            has_addr_marker=has_addr_marker,
            has_negated_cancel=has_negated_cancel,
            is_ambiguous_hour=time_info.is_ambiguous_hour,
        )
        if decision.category == "HUMAN_REQUEST":
            return RuleMatch(intent="human_request")
        if decision.category == "AFFIRMATIVE":
            return RuleMatch(intent="confirm_pending")
        if decision.category == "NEGATIVE":
            if decision.switch_intent == "cod_reattempt":
                return RuleMatch(intent="request_new_schedule")
            return RuleMatch(intent="reject_pending")
        if decision.category == "AMBIGUOUS":
            return RuleMatch(intent="clarify_pending")
        if decision.category == "CORRECTION":
            if decision.switch_intent == "address_update":
                addr = _extract_structured_address(raw_text, default_city)
                if not addr["pincode"] and not re.search(r"\d", raw_text):
                    return RuleMatch(intent="request_new_address")
                return RuleMatch(intent="address_update", payload=addr)
            if decision.switch_intent == "prepaid":
                return RuleMatch(intent="prepaid", payload={"mode": "prepaid"})
            if decision.switch_intent == "rto":
                return RuleMatch(intent="rto", payload={"reason": "customer_requested_return"})
            if decision.switch_intent == "reattempt":
                base_date = decision.updated_date or nearest_valid_ist_date(
                    reference_today + timedelta(days=1), reference_today
                )
                return _build_reattempt_match(
                    base_date,
                    decision.updated_slot,
                    date_explicit=(decision.updated_date is not None),
                )
            if decision.needs_new_schedule:
                return RuleMatch(intent="request_new_schedule")
            if pending_action == "reattempt" and (
                decision.updated_slot is not None
                or decision.updated_date is not None
                or time_info.is_ambiguous_hour
                or time_info.is_unsupported_time
            ):
                base_date_str = str((pending_payload or {}).get("date") or "")
                try:
                    base_date = decision.updated_date or (
                        date.fromisoformat(base_date_str)
                        if base_date_str
                        else nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
                    )
                except ValueError:
                    base_date = nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
                # Never inherit the stale slot if the new message introduces unresolved time ambiguity/unsupported time.
                new_slot: SlotType | None = (
                    None
                    if (time_info.is_ambiguous_hour or time_info.is_unsupported_time)
                    else (decision.updated_slot or (pending_payload or {}).get("slot"))
                )
                return _build_reattempt_match(
                    base_date,
                    new_slot,
                    date_explicit=True,
                )

    if (
        state == "awaiting_confirmation"
        and pending_action == "reattempt"
        and time_info.is_ambiguous_hour
        and pending_payload
        and pending_payload.get("date")
    ):
        return _build_reattempt_match(
            req_date or date.fromisoformat(str(pending_payload["date"])),
            None,
            date_explicit=True,
        )

    if is_human_request(match_text):
        return RuleMatch(intent="human_request")

    has_negated_human = has_negated_human_mention(match_text)
    has_meta_stop_or_refusal = bool(_META_STOP_OR_NEGATED_ACTION_RE.search(match_text))

    # Guard against negated cancellation, negated meta-actions, or declined human/prepaid/address
    # without any positive replacement intent/schedule.
    if (
        has_negated_cancel
        or has_negated_human
        or has_negated_prepaid
        or (has_negated_address and not has_six_digit_pin)
        or has_meta_stop_or_refusal
    ) and req_date is None and slot is None and not has_rto and not has_prepaid and not has_addr_marker:
        if re.search(r"\b(?:time|slot|date|schedule)\s+(?:change|badalna|update)\b", lower):
            return RuleMatch(intent="clarify", payload={"clarify_type": "schedule_deferral"})
        return RuleMatch(intent="clarify")

    # Targeted local semantic clarifications (e.g. "payment abhi nahi hai", "delivery thodi late krdo",
    # "aj ghar pe ni hu", "bhai mujhe samajh nahi aa raha") before falling back to generic menus.
    if sem.targeted_clarify_type in {
        "payment_options",
        "schedule_deferral",
        "out_of_home_schedule",
        "help_overview",
    } and req_date is None and slot is None and not has_rto and not has_prepaid and not has_addr_marker:
        return RuleMatch(
            intent="clarify",
            payload={"clarify_type": sem.targeted_clarify_type},
        )

    # Negation & ambiguity safety: check BEFORE reattempt or generic RTO triggers.
    # For example, "kal mat bhejna", "do not send tomorrow", or Tamil "நாளை அனுப்ப வேண்டாம்"
    # must ask for clarification instead of scheduling a reattempt or forcing RTO.
    if (has_negated_delivery and not has_explicit_rto) or (
        has_ambiguity and (req_date is not None or slot is not None or has_rto or has_prepaid)
    ):
        if sem.targeted_clarify_type in {"out_of_home_schedule", "schedule_deferral"}:
            return RuleMatch(intent="clarify", payload={"clarify_type": sem.targeted_clarify_type})
        return RuleMatch(intent="clarify")

    # Tamil negation with a date/slot and "வேண்டாம்" without explicit cancel verbs or contrastive day -> clarify.
    if (
        (req_date is not None or slot is not None)
        and "வேண்டாம்" in raw_text
        and not has_explicit_rto
        and not has_contrastive_day
        and not has_negated_cancel
        and not has_negated_prepaid
        and not has_negated_address
        and not has_negated_human
    ):
        return RuleMatch(intent="clarify")

    # Context 3: Awaiting only slot when date was already captured (ONLY reuse date if no new date/invalid day was mentioned!).
    if state == "awaiting_slot" and pending_payload and req_date is None and (slot or time_info.is_ambiguous_hour):
        base_d = date.fromisoformat(str(pending_payload["date"]))
        return _build_reattempt_match(base_d, slot, date_explicit=True)

    # Context 4: Awaiting only date when slot was already captured.
    if state == "awaiting_date" and pending_payload and req_date is not None and slot is None and not time_info.is_ambiguous_hour:
        saved_slot = pending_payload.get("slot")
        return _build_reattempt_match(req_date, saved_slot, date_explicit=True)

    if has_prepaid and (req_date is not None or slot is not None) and not re.search(
        r"\b(?:instead|rather|actually|nahi|cancel|switch)\b|बल्कि|नहीं",
        lower,
    ):
        return RuleMatch(intent="clarify")

    if has_rto and (req_date is not None or slot is not None) and (
        "?" in raw_text or "या" in raw_text or bool(re.search(r"\b(?:or|ya)\b", lower))
    ) and not re.search(r"\b(?:instead|rather|actually)\b", lower):
        return RuleMatch(intent="clarify")

    if has_rto:
        return RuleMatch(intent="rto", payload={"reason": "customer_requested_return"})

    if has_prepaid:
        return RuleMatch(intent="prepaid", payload={"mode": "prepaid"})

    if has_addr_marker or (
        state in {"awaiting_reply", "awaiting_pincode"}
        and pending_action == "address_update"
        and (bool(_PINCODE_TOKEN_RE.search(raw_text)) or ("," in raw_text and bool(re.search(r"\d", raw_text))))
    ):
        addr = _extract_structured_address(raw_text, default_city)
        if not addr["line1"] and not addr["landmark"]:
            return RuleMatch(intent="request_new_address")
        return RuleMatch(intent="address_update", payload=addr)

    if req_date is not None or slot is not None or time_info.is_ambiguous_hour:
        chosen_date = req_date or (
            date.fromisoformat(str(pending_payload["date"]))
            if state == "awaiting_slot" and pending_payload and pending_payload.get("date")
            else nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
        )
        return _build_reattempt_match(chosen_date, slot, date_explicit=(req_date is not None))

    return None
