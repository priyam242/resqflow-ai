"""Safe, entity-preserving language normalization for informal and misspelled customer text.

Never modifies raw customer input in place; emits a derived matching view alongside
token-level normalization metadata while protecting negation boundaries, numeric IDs,
pincodes, dates, clock times, AWBs, currency amounts, and valid common English/Hinglish words.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field


@dataclass(frozen=True)
class NormalizedTextResult:
    """Preserves original input alongside safely normalized matching text."""

    raw_text: str
    normalized_text: str
    corrections: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    @property
    def has_corrections(self) -> bool:
        return bool(self.corrections)


# Closed canonical domain stems eligible as fuzzy / skeleton correction targets (len >= 4).
_CANONICAL_STEMS: tuple[str, ...] = (
    "cancel",
    "cancelled",
    "cancelling",
    "cancellation",
    "return",
    "returned",
    "refuse",
    "refused",
    "refusing",
    "refund",
    "order",
    "ordered",
    "parcel",
    "shipment",
    "package",
    "delivery",
    "deliver",
    "delivered",
    "reschedule",
    "reattempt",
    "attempt",
    "tomorrow",
    "today",
    "parso",
    "morning",
    "afternoon",
    "evening",
    "address",
    "pincode",
    "payment",
    "prepaid",
    "online",
    "change",
    "update",
    "confirm",
    "confirmed",
    "agent",
    "human",
    "support",
    "unsubscribe",
    "messages",
    "notifications",
    "please",
    "wrong",
    "later",
    "delay",
    "weekend",
    "saturday",
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "samajh",
    "bhejo",
    "bhej",
    "karna",
    "kardo",
    "wapas",
    "subah",
    "dopahar",
    "shaam",
    "chahiye",
    "paise",
)

# Unambiguous common Hinglish/SMS abbreviations (strictly whole lowercase word match).
_EXPLICIT_ABBREV_MAP: dict[str, str] = {
    "cncl": "cancel",
    "cancl": "cancel",
    "cancle": "cancel",
    "ordr": "order",
    "dlvry": "delivery",
    "dlvr": "deliver",
    "delivry": "delivery",
    "addrss": "address",
    "addrs": "address",
    "adrs": "address",
    "pymnt": "payment",
    "pmnt": "payment",
    "paymnt": "payment",
    "prepai": "prepaid",
    "prepiad": "prepaid",
    "reschdl": "reschedule",
    "tmr": "tomorrow",
    "tmrw": "tomorrow",
    "tomo": "tomorrow",
    "tdy": "today",
    "prso": "parso",
    "subh": "subah",
    "mrng": "morning",
    "morn": "morning",
    "evng": "evening",
    "evning": "evening",
    "aftrnoon": "afternoon",
    "afternon": "afternoon",
    "aftrnon": "afternoon",
    "dophr": "dopahar",
    "shamm": "shaam",
    "krdo": "kardo",
    "krdona": "kardo",
    "krna": "karna",
    "kro": "karo",
    "krne": "karne",
    "krni": "karni",
    "krdijye": "kar dijiye",
    "bhejdo": "bhej do",
    "bhejdena": "bhej dena",
    "nhi": "nahi",
    "nhn": "nahi",
    "smjh": "samajh",
    "mene": "maine",
    "plz": "please",
    "pls": "please",
    "msg": "message",
    "msgs": "messages",
    "kl": "kal",
    "aj": "aaj",
}

# Negation, consent, short function words, and valid English/Hindi homographs that must NEVER
# be rewritten into another word by fuzzy edit distance (e.g., "charge" != "change", "other" != "order").
_PROTECTED_TOKENS: frozenset[str] = frozenset(
    {
        *_CANONICAL_STEMS,
        "no",
        "not",
        "dont",
        "never",
        "cannot",
        "cant",
        "wont",
        "nahi",
        "nahin",
        "mat",
        "yes",
        "yeah",
        "yep",
        "ok",
        "okay",
        "sure",
        "haan",
        "han",
        "charge",
        "charges",
        "chance",
        "chances",
        "candle",
        "candles",
        "candy",
        "cancer",
        "camel",
        "other",
        "letter",
        "latter",
        "water",
        "better",
        "center",
        "parent",
        "anger",
        "danger",
        "finger",
        "mango",
        "shampoo",
        "wait",
        "want",
        "went",
        "send",
        "sent",
        "date",
        "late",
        "gate",
        "rate",
        "mate",
        "name",
        "same",
        "game",
        "home",
        "house",
        "road",
        "street",
        "lane",
        "flat",
        "sector",
        "park",
        "nagar",
        "colony",
        "come",
        "some",
        "time",
        "fine",
        "line",
        "mine",
        "nine",
        "will",
        "call",
        "hall",
        "wall",
        "tall",
        "back",
        "pack",
        "lack",
        "track",
        "right",
        "night",
        "might",
        "light",
        "hold",
        "cold",
        "told",
        "sold",
        "word",
        "work",
        "good",
        "food",
        "need",
        "keep",
        "week",
        "book",
        "look",
        "stop",
        "shop",
        "drop",
        "help",
        "part",
        "past",
        "last",
        "fast",
        "post",
        "cost",
        "lost",
        "most",
        "just",
        "must",
        "best",
        "rest",
        "test",
        "next",
        "text",
        "done",
        "none",
        "make",
        "take",
        "give",
        "live",
        "save",
        "have",
        "move",
        "more",
        "here",
        "there",
        "where",
        "when",
        "then",
        "than",
        "this",
        "that",
        "with",
        "from",
        "your",
        "they",
        "them",
        "what",
        "which",
        "would",
        "could",
        "should",
        "after",
        "before",
        "about",
        "under",
        "only",
        "already",
        "again",
        "around",
        "maybe",
        "cash",
        "card",
        "link",
        "money",
        "amount",
        "bhai",
        "yaar",
        "pehle",
        "jagah",
        "thodi",
        "baad",
        "abhi",
        "ghar",
        "lena",
        "dena",
        "raha",
        "rahi",
        "rehne",
        "wala",
        "mein",
        "baje",
        "sahi",
        "galat",
        "pata",
        "hindi",
        "tamil",
        "english",
        "hind",
        "only",
    }
)


def _damerau_levenshtein_bounded(a: str, b: str, max_dist: int = 1) -> int:
    """Compute Optimal String Alignment (Damerau-Levenshtein) with early exit > max_dist."""
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if a == b:
        return 0
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        dp[i][0] = i
    for j in range(lb + 1):
        dp[0][j] = j
    for i in range(1, la + 1):
        row_min = max_dist + 1
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            val = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                val = min(val, dp[i - 2][j - 2] + 1)
            dp[i][j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist and i < la:
            pass
    return dp[la][lb]


def _consonant_skeleton(word: str) -> str:
    """Drop non-leading vowels and collapse consecutive duplicate consonants."""
    if not word:
        return ""
    head = word[0]
    rest = [c for c in word[1:] if c not in {"a", "e", "i", "o", "u"}]
    dedup: list[str] = [head]
    for ch in rest:
        if ch != dedup[-1]:
            dedup.append(ch)
    return "".join(dedup)


def _build_unique_skeleton_index() -> dict[str, str]:
    buckets: dict[str, list[str]] = {}
    base_targets = [
        "cancel",
        "order",
        "parcel",
        "shipment",
        "delivery",
        "deliver",
        "reschedule",
        "reattempt",
        "tomorrow",
        "morning",
        "afternoon",
        "evening",
        "address",
        "pincode",
        "payment",
        "prepaid",
        "change",
        "update",
        "confirm",
        "unsubscribe",
        "messages",
        "notifications",
        "samajh",
    ]
    for stem in base_targets:
        sk = _consonant_skeleton(stem)
        if len(sk) >= 3:
            buckets.setdefault(sk, []).append(stem)
    return {sk: words[0] for sk, words in buckets.items() if len(words) == 1}


_UNIQUE_SKELETON_MAP: dict[str, str] = _build_unique_skeleton_index()
_REPEAT_CHARS_RE = re.compile(r"([A-Za-z])\1{2,}")
_DOUBLE_CHARS_RE = re.compile(r"([A-Za-z])\1+")
_WORD_OR_SEP_RE = re.compile(r"([A-Za-z0-9'\-]+|[^\w\s]+|\s+|[^\sA-Za-z0-9'\-]+)")

# Address marker words after which street/building tokens should not be fuzzy-rewritten.
_ADDRESS_CONTEXT_TRIGGER_RE = re.compile(
    r"\b(?:flat|house|h\.?no|plot|sector|block|road|rd|street|st|lane|avenue|marg|colony|nagar|vihar|enclave|near|opp|opposite|behind|landmark)\b",
    re.IGNORECASE,
)


def _match_fuzzy_canonical(token_lower: str) -> str | None:
    """Safely map an unrecognized >=4 char lowercase word to a unique canonical domain stem."""
    if len(token_lower) < 4 or not token_lower.isalpha():
        return None
    if token_lower in _PROTECTED_TOKENS:
        return None

    # 1. Exact unambiguous abbreviation dictionary.
    if token_lower in _EXPLICIT_ABBREV_MAP:
        return _EXPLICIT_ABBREV_MAP[token_lower]

    # 2. Collapse triple+ repeated letters first (e.g. "cannncle" -> "cancl", "orderrr" -> "order").
    collapsed = _REPEAT_CHARS_RE.sub(r"\1\1", token_lower)
    dedup_doubles = _DOUBLE_CHARS_RE.sub(r"\1", token_lower)
    candidates_forms = [token_lower]
    for form in (collapsed, dedup_doubles):
        if form not in candidates_forms and len(form) >= 4:
            if form in _CANONICAL_STEMS:
                return form
            if form in _EXPLICIT_ABBREV_MAP:
                return _EXPLICIT_ABBREV_MAP[form]
            candidates_forms.append(form)

    # 3. Bounded Damerau-Levenshtein distance <= 1 (requiring identical first char for 4-char words).
    for form in candidates_forms:
        if form in _PROTECTED_TOKENS:
            return None
        matches: list[str] = []
        for stem in _CANONICAL_STEMS:
            if abs(len(form) - len(stem)) > 1:
                continue
            if len(form) == 4 and form[0] != stem[0]:
                continue
            if _damerau_levenshtein_bounded(form, stem, max_dist=1) <= 1:
                matches.append(stem)
        if len(matches) == 1:
            return matches[0]
        # Allow plural/inflected overlap resolving to same root prefix (e.g., cancel/cancelled? distinct lengths prevent tie, so check root):
        if matches and len({m[:5] for m in matches}) == 1:
            return min(matches, key=len)

    # 4. Unique consonant-skeleton match for vowel-omitted typos >=4 chars (e.g., "cancell" / "pymnt" / "delivry").
    sk = _consonant_skeleton(token_lower)
    if len(sk) >= 3 and sk in _UNIQUE_SKELETON_MAP:
        target = _UNIQUE_SKELETON_MAP[sk]
        # Ensure skeleton shares first letter to avoid unrelated consonants colliding.
        if token_lower[0] == target[0]:
            return target

    return None


def normalize_customer_text(raw_text: str) -> NormalizedTextResult:
    """Return entity-preserving normalized matching text without mutating raw input semantics.

    Protects numbers, 6-digit pincodes, ISO dates, AWBs, clock expressions, capitalized
    proper names, negation boundaries, and street address bodies.
    """
    text = unicodedata.normalize("NFKC", raw_text or "")
    # Normalize repeated punctuation for pattern clarity while preserving meaning.
    text = re.sub(r"([?!.,])\1+", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return NormalizedTextResult(raw_text=raw_text or "", normalized_text="")

    # Pre-split tokens while tracking whether a street address marker appeared earlier in this turn.
    raw_chunks = _WORD_OR_SEP_RE.findall(text)
    out_chunks: list[str] = []
    corrections: list[tuple[str, str]] = []
    in_street_context = False

    # Inspect pure word sequence for contextual Hinglish contractions ("ni hu", "nhi h", "krna h").
    word_positions = [
        (idx, tok) for idx, tok in enumerate(raw_chunks) if re.fullmatch(r"[A-Za-z0-9'\-]+", tok)
    ]

    for pos_i, (idx, tok) in enumerate(word_positions):
        # Nothing inside non-word slots is altered here; process loop builds replacements per index.
        _ = (pos_i, idx, tok)

    # Map idx -> replacement cleanly.
    replacements: dict[int, str] = {}
    for pos_i, (idx, tok) in enumerate(word_positions):
        lower = tok.lower()
        prev_tok = word_positions[pos_i - 1][1].lower() if pos_i > 0 else ""
        next_tok = word_positions[pos_i + 1][1].lower() if pos_i + 1 < len(word_positions) else ""

        # Never alter alphanumeric IDs (AWBs like DLV378A100205), numbers, pincodes, or dashed tokens with digits.
        if any(ch.isdigit() for ch in tok):
            continue
        # Never alter capitalized acronyms/initials/proper names unless entire message is ALL CAPS shouting.
        if tok[0].isupper() and not text.isupper() and lower not in _EXPLICIT_ABBREV_MAP:
            continue
        # Once inside an explicit street/landmark body, freeze street/place tokens untouched.
        if _ADDRESS_CONTEXT_TRIGGER_RE.fullmatch(lower):
            in_street_context = True
            continue
        if in_street_context:
            continue

        # Safe Hinglish copula / negation contextual normalization:
        if lower == "nhi":
            replacements[idx] = "nahi"
            corrections.append((tok, "nahi"))
            continue
        if lower == "ni" and (
            next_tok in {"hu", "hoon", "hun", "hai", "h", "lena", "krna", "karna", "chahiye", "bhejna", "milunga", "aaunga", "rahunga"}
            or prev_tok in {"pe", "par", "abhi", "ab", "bilkul"}
        ):
            replacements[idx] = "nahi"
            corrections.append((tok, "nahi"))
            continue
        if lower == "mt" and (
            next_tok in {"kar", "karo", "karna", "karne", "karni", "kro", "krna", "krne", "krni", "krdo", "bhej", "bhejo", "bhejna", "ana", "aana", "roko", "cancel", "cancle", "cancl"}
            or prev_tok in {"cancel", "cancle", "cancl", "order", "ordr", "return", "rto", "delivery", "dlvry"}
        ):
            replacements[idx] = "mat"
            corrections.append((tok, "mat"))
            continue
        if lower == "h" and prev_tok in {"nahi", "nhi", "krna", "karna", "chahiye", "abhi", "kya", "hai"}:
            replacements[idx] = "hai"
            corrections.append((tok, "hai"))
            continue
        # Short unambiguous lowercase abbreviations ("kl", "aj", "krdo", "tmrw") outside capitalized initials.
        if lower in _EXPLICIT_ABBREV_MAP and (len(lower) >= 3 or (tok.islower() and pos_i >= 0)):
            mapped = _EXPLICIT_ABBREV_MAP[lower]
            # Avoid turning "aj" inside standalone non-Hinglish English contexts unless Hinglish/time cues exist.
            if lower in {"kl", "aj"}:
                hinglish_time_ctx = {
                    "subah", "subh", "shaam", "sham", "sam", "dopahar", "raat",
                    "ghar", "pe", "par", "nahi", "nhi", "ni", "bhej", "bhejo", "bhejna",
                    "ana", "aana", "mat", "delivery", "morning", "evening", "afternoon",
                }
                if prev_tok in hinglish_time_ctx or next_tok in hinglish_time_ctx:
                    replacements[idx] = mapped
                    corrections.append((tok, mapped))
                continue
            replacements[idx] = mapped
            corrections.append((tok, mapped))
            continue

        # Bounded generalized typo correction for >=4 char unknown tokens.
        if len(lower) >= 4 and lower.isalpha():
            fuzzy = _match_fuzzy_canonical(lower)
            if fuzzy and fuzzy != lower:
                replacements[idx] = fuzzy
                corrections.append((tok, fuzzy))

    for idx, chunk in enumerate(raw_chunks):
        out_chunks.append(replacements.get(idx, chunk))

    normalized = re.sub(r"\s+", " ", "".join(out_chunks)).strip()
    return NormalizedTextResult(
        raw_text=raw_text or "",
        normalized_text=normalized,
        corrections=tuple(corrections),
    )
