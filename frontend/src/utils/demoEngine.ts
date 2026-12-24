import type { ConversationDetail, DecisionExplanation, TimelineEvent } from "../types";

export interface DemoPendingPayload {
  date?: string;
  slot?: "morning" | "afternoon" | "evening";
  line1?: string;
  landmark?: string;
  city?: string;
  pincode?: string;
  reason?: string;
  mode?: string;
}

export interface DemoSimOutput {
  updatedDetail: ConversationDetail;
  updatedPending: DemoPendingPayload | null;
  bannerText?: string;
  previewText: string;
}

type DemoLang = "en" | "hi" | "hinglish" | "ta";
type SlotType = "morning" | "afternoon" | "evening";

export function getIstClockParts(nowMs: number = Date.now()): {
  dateStr: string;
  year: number;
  month: number;
  day: number;
  weekday: number;
  hour: number;
  minute: number;
} {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date(nowMs));
  const map: Record<string, string> = {};
  for (const p of parts) map[p.type] = p.value;
  const year = Number(map.year);
  const month = Number(map.month);
  const day = Number(map.day);
  const hour = Number(map.hour) % 24;
  const minute = Number(map.minute);
  const utcDay = new Date(Date.UTC(year, month - 1, day));
  return {
    dateStr: `${map.year}-${map.month}-${map.day}`,
    year,
    month,
    day,
    weekday: utcDay.getUTCDay(), // 0 = Sun .. 6 = Sat
    hour,
    minute,
  };
}

function addDaysIso(baseYear: number, baseMonth: number, baseDay: number, delta: number): {
  iso: string;
  weekday: number;
} {
  const d = new Date(Date.UTC(baseYear, baseMonth - 1, baseDay + delta));
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return { iso: `${y}-${m}-${day}`, weekday: d.getUTCDay() };
}

function diffDaysFromToday(targetIso: string, nowMs: number): number {
  const today = getIstClockParts(nowMs);
  const [ty, tm, td] = targetIso.split("-").map(Number);
  const tUtc = Date.UTC(ty, tm - 1, td);
  const bUtc = Date.UTC(today.year, today.month - 1, today.day);
  return Math.round((tUtc - bUtc) / 86_400_000);
}

function nearestValidIstDate(targetIso: string, nowMs: number): string {
  const today = getIstClockParts(nowMs);
  const delta = Math.max(0, Math.min(3, diffDaysFromToday(targetIso, nowMs)));
  const clamped = addDaysIso(today.year, today.month, today.day, delta);
  if (clamped.weekday !== 0) return clamped.iso;
  for (const offset of [1, -1, 2, -2]) {
    const nextDelta = delta + offset;
    if (nextDelta >= 0 && nextDelta <= 3) {
      const alt = addDaysIso(today.year, today.month, today.day, nextDelta);
      if (alt.weekday !== 0) return alt.iso;
    }
  }
  return addDaysIso(today.year, today.month, today.day, 0).iso;
}

function transliterateIndicDigits(text: string): string {
  const map: Record<string, string> = {
    "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
    "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
  };
  return text.replace(/[०-९]/g, (ch) => map[ch] ?? ch);
}

function detectDemoLanguage(text: string, fallback: string | null | undefined): DemoLang {
  const normFallback: DemoLang =
    fallback === "hi" || fallback === "hinglish" || fallback === "ta" ? fallback : "en";
  if (/[\u0900-\u097F]/.test(text)) return "hi";
  if (/[\u0B80-\u0BFF]/.test(text)) return "ta";
  const words = text.toLowerCase().match(/[a-z]+/g) ?? [];
  if (words.length === 0) return normFallback;
  const hinglishMarkers = new Set([
    "haan", "haa", "han", "nahi", "nahin", "pakka", "bilkul", "theek", "thik", "sahi",
    "kardo", "krdo", "karo", "karna", "krna", "ruko", "abhi", "bhai", "kal", "kl",
    "parso", "prso", "aaj", "aj", "subah", "subhe", "subha", "dopahar", "dopher",
    "shaam", "sham", "saam", "baje", "bje", "galat", "ghar", "paas", "chahiye",
    "hai", "hain", "bhej", "bhejo", "bhejna", "wapas", "mat", "band", "mein", "ko",
    "se", "ka", "ki", "ke", "pe", "raat", "aadhi", "adhi", "kar", "de", "pata",
  ]);
  const neutralTokens = new Set([
    "yes", "no", "ok", "okay", "done", "confirm", "confirmed", "sure", "yep", "yeah",
    "nope", "correct", "cancel", "stop", "thanks", "thank", "fine", "right", "good",
    "hmm", "k", "plz", "pls", "please", "am", "pm", "morning", "afternoon", "evening",
    "noon", "midday", "midnight", "mon", "tue", "wed", "thu", "fri", "sat", "sun",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "cash", "cod", "prepaid", "upi", "online",
  ]);
  if (words.some((w) => hinglishMarkers.has(w))) return "hinglish";
  if (words.every((w) => neutralTokens.has(w))) return normFallback;
  return "en";
}

function normalizeTokenText(text: string): string {
  return text
    .toLowerCase()
    .replace(/[!.,।?'"`~@#$%^&*()_+=\[\]{};:<>\\/|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function hasExactWord(norm: string, words: Set<string>): boolean {
  return norm.split(" ").some((t) => words.has(t));
}

const AFFIRMATIVE_EXACT = new Set([
  "yes", "yes please", "yes confirm", "yes correct", "correct", "ok", "okay",
  "sure", "confirm", "confirmed", "yep", "yeah", "haan", "haa", "han",
  "haan sahi hai", "ha sahi hai", "haanji", "ha ji", "theek hai", "thik hai",
  "pakka", "bilkul", "krdo", "kardo", "haan pakka", "sahi hai",
  "हाँ", "हाँ सही है", "जी", "जी हाँ", "ठीक है", "बिल्कुल",
  "ஆம்", "ஆம் சரி", "ஆமாம்", "சரி",
]);

const NEGATIVE_EXACT = new Set([
  "no", "nope", "wrong", "nahi", "nahin", "mat", "galat",
  "not ok", "not okay", "nahi chahiye", "नहीं", "गलत", "இல்லை", "தவறு",
]);

interface ParsedTime {
  slot: SlotType | null;
  hour24: number | null;
  minute: number;
  exactLabel: string | null;
  ambiguousHour: boolean;
  unsupportedTime: boolean;
  contrastive: boolean;
  alternativeChoice: boolean;
}

function parseSingleTimeClause(
  lower: string,
  normalized: string,
  explicitSlot: SlotType | null,
  hasMidnight: boolean,
  hasNight: boolean,
  hasNoon: boolean
): ParsedTime {
  const mAmpm = lower.match(/(?<![a-z0-9])([1-9]|1[0-2])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)\b/i);
  if (mAmpm) {
    const hr12 = Number(mAmpm[1]);
    const minsInt = Number(mAmpm[2] || 0);
    const minsStr = mAmpm[2] || "00";
    const mer = mAmpm[3].replace(/\./g, "").toLowerCase();
    const hr24 = (hr12 % 12) + (mer === "pm" ? 12 : 0);
    const label = mAmpm[2] ? `${hr12}:${minsStr} ${mer.toUpperCase()}` : `${hr12} ${mer.toUpperCase()}`;
    if (hr24 < 6 || hr24 >= 22) {
      return { slot: null, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
    }
    const inferred: SlotType = hr24 < 12 ? "morning" : hr24 < 16 ? "afternoon" : "evening";
    return { slot: explicitSlot ?? inferred, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
  }

  const m24 = lower.match(/(?<![a-z0-9:])([01]?\d|2[0-3]):([0-5]\d)(?!\d|\s*(?:baje|bje|बजे|a\.?m\.?|p\.?m\.?))/i);
  if (m24) {
    let hr24 = Number(m24[1]);
    const minsStr = m24[2];
    const minsInt = Number(minsStr);
    if (hasMidnight) {
      hr24 = 0;
    } else if (hasNight) {
      if (hr24 === 12 || (hr24 >= 1 && hr24 <= 5) || (hr24 >= 10 && hr24 <= 11)) {
        hr24 = hr24 === 12 ? 0 : hr24 >= 10 ? hr24 + 12 : hr24;
      } else if (hr24 >= 7 && hr24 <= 9) {
        hr24 += 12;
      }
    } else if ((explicitSlot === "afternoon" || explicitSlot === "evening") && hr24 >= 1 && hr24 <= 11) {
      hr24 += 12;
    }
    const label = `${String(hr24).padStart(2, "0")}:${minsStr}`;
    if (hr24 < 6 || hr24 >= 22) {
      return { slot: null, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
    }
    const inferred: SlotType = hr24 < 12 ? "morning" : hr24 < 16 ? "afternoon" : "evening";
    return { slot: explicitSlot ?? inferred, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
  }

  const mBaje = lower.match(/(?<![a-z0-9])([1-9]|1\d|2[0-3])(?::([0-5]\d))?\s*(?:baje|bje|बजे)(?!\w)/i);
  const mIndic = !mBaje
    ? normalized.match(/(?:நள்ளிரவு|நண்பகல்|மதியம்|காலை|மாலை|இரவு|रात|दोपहर|सुबह|शाम)\s*([1-9]|1\d|2[0-3])(?::([0-5]\d))?(?!\d)/)
    : null;
  const mHr = mBaje || mIndic;
  if (mHr) {
    const hrRaw = Number(mHr[1]);
    const minsStr = mHr[2];
    const minsInt = Number(minsStr || 0);
    const suffix = mBaje ? " baje" : "";
    const label = `${hrRaw}${minsStr ? `:${minsStr}` : ""}${suffix}`.trim();

    if (hasMidnight || (hasNight && (hrRaw === 12 || hrRaw >= 10 || (hrRaw >= 1 && hrRaw <= 5)))) {
      const hr24n = hrRaw === 12 ? 0 : hrRaw >= 10 && hrRaw <= 11 ? hrRaw + 12 : hrRaw;
      return { slot: null, hour24: hr24n, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
    }
    if (hasNight && hrRaw >= 7 && hrRaw <= 9) {
      return { slot: "evening", hour24: hrRaw + 12, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
    }
    if (explicitSlot !== null) {
      const hr24 = (explicitSlot === "afternoon" || explicitSlot === "evening") && hrRaw >= 1 && hrRaw <= 11 ? hrRaw + 12 : hrRaw;
      if (hr24 < 6 || hr24 >= 22) {
        return { slot: null, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
      }
      return { slot: explicitSlot, hour24: hr24, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
    }
    if (hrRaw >= 13 && hrRaw <= 23) {
      if (hrRaw >= 22) {
        return { slot: null, hour24: hrRaw, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
      }
      const inferred: SlotType = hrRaw < 16 ? "afternoon" : "evening";
      return { slot: inferred, hour24: hrRaw, minute: minsInt, exactLabel: label, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
    }
    return { slot: null, hour24: null, minute: minsInt, exactLabel: label, ambiguousHour: true, unsupportedTime: false, contrastive: false, alternativeChoice: false };
  }

  if (hasMidnight) {
    return { slot: null, hour24: 0, minute: 0, exactLabel: "12:00 AM", ambiguousHour: false, unsupportedTime: true, contrastive: false, alternativeChoice: false };
  }
  if (hasNoon && explicitSlot === "afternoon") {
    return { slot: "afternoon", hour24: 12, minute: 0, exactLabel: "12:00 PM", ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
  }
  return { slot: explicitSlot, hour24: null, minute: 0, exactLabel: null, ambiguousHour: false, unsupportedTime: false, contrastive: false, alternativeChoice: false };
}

function parseDemoTime(text: string): ParsedTime {
  const normalized = transliterateIndicDigits(text || "");
  const lower = normalized.toLowerCase();

  const hasMidnight =
    /\b(?:midnight|aadhi\s+raat|adhi\s+raat|late\s+night)\b/i.test(lower) ||
    /आधी रात|मध्यरात्रि|நள்ளிரவு/.test(normalized);
  const hasNight = hasMidnight || /\b(?:night|raat|rat)\b/i.test(lower) || /रात|रात्रि|இரவு/.test(normalized);
  const hasNoon = /\b(?:noon|midday)\b/i.test(lower) || /मध्याह्न|நண்பகல்/.test(normalized);

  let explicitSlot: SlotType | null = null;
  if (/\b(?:morning|mrng|morn|subah|subhe|subha|subh|savere|svere)\b/i.test(lower) || /सुबह|सवेरे|காலை/.test(normalized)) {
    explicitSlot = "morning";
  } else if (/\b(?:afternoon|aftrnoon|dopahar|dopaher|dopher|dophar|noon|midday)\b/i.test(lower) || /दोपहर|मध्याह्न|மதியம்|நண்பகல்/.test(normalized)) {
    explicitSlot = "afternoon";
  } else if (
    /\b(?:evening|evning|evenig|evng|shaam|sham|shaamko|samko)\b/i.test(lower) ||
    /\b(?:office\s+ke\s+baad|after\s+office|after\s+work)\b/i.test(lower) ||
    /\b(?:aaj|aj|kal|kl|parso|prso|sun|sunday|mon|monday|tue|tuesday|wed|wednesday|thu|thursday|fri|friday|sat|saturday)\s+(?:ko\s+)?(?:sam|saam)\b/i.test(lower) ||
    /\b(?:sam|saam)\s+(?:ko|me|mein|m|\d{1,2})\b/i.test(lower) ||
    /\d{1,2}(?::\d{2})?\s*(?:baje|bje|बजे)\s*(?:sam|saam)\b/i.test(lower) ||
    /शाम|सांझ|ऑफिस के बाद|மாலை/.test(normalized)
  ) {
    explicitSlot = "evening";
  }

  const contrastSlotMatch = lower.match(
    /\b(?:morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b[^,।]{0,12}\b(?:nahi|nahin|mat|not)\b[^,।]{0,12}\b(morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\b/i
  );
  if (contrastSlotMatch) {
    const target = contrastSlotMatch[1].toLowerCase();
    explicitSlot = target.startsWith("morn") || target.startsWith("sub")
      ? "morning"
      : target.startsWith("aft") || target.startsWith("doph") || target.startsWith("dop")
      ? "afternoon"
      : "evening";
  } else if (
    /\b(?:morning|subah|subhe|subha|afternoon|dopahar|dopher|evening|shaam|sham|sam|saam)\s*(?:ko|mein|me)?\s*(?:nahi|nahin|mat|not)\b/i.test(lower)
  ) {
    explicitSlot = null;
  }

  const spanRegex =
    /(?<![a-z0-9])(?:[1-9]|1[0-2])(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b|(?<![a-z0-9:])(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)|(?<![a-z0-9])(?:[1-9]|1\d|2[0-3])(?::[0-5]\d)?\s*(?:baje|bje|बजे)(?!\w)/gi;
  const spans = Array.from(lower.matchAll(spanRegex));
  if (spans.length >= 2) {
    const first = spans[0];
    const last = spans[spans.length - 1];
    const between = lower.slice((first.index ?? 0) + first[0].length, last.index ?? 0);
    if (/\b(?:nahi|nahin|mat|not|instead|rather|actually|balki)\b|नहीं|मत|வேண்டாம்/.test(between)) {
      const sliceL = lower.slice(last.index ?? 0);
      const sliceN = normalized.slice(last.index ?? 0);
      const picked = parseSingleTimeClause(
        sliceL,
        sliceN,
        null,
        /\bmidnight\b/i.test(sliceL),
        /\b(?:night|raat|rat)\b|रात|रात्रि|இரவு/i.test(sliceL),
        /\b(?:noon|midday)\b|मध्याह्न|நண்பகல்/i.test(sliceL)
      );
      return { ...picked, contrastive: true };
    }
    if (/\b(?:or|ya|either)\b|\/|या|அல்லது/.test(between)) {
      return {
        slot: null,
        hour24: null,
        minute: 0,
        exactLabel: `${first[0]} / ${last[0]}`,
        ambiguousHour: true,
        unsupportedTime: false,
        contrastive: false,
        alternativeChoice: true,
      };
    }
  }

  const single = parseSingleTimeClause(lower, normalized, explicitSlot, hasMidnight, hasNight, hasNoon);
  return contrastSlotMatch ? { ...single, contrastive: true } : single;
}

interface ParsedDate {
  dateIso: string | null;
  invalidOrOob: boolean;
  invalidCalendar: boolean;
  contrastive: boolean;
  alternativeDates: boolean;
}

const WEEKDAY_SPECS: Array<[number, RegExp]> = [
  [0, /(?:\b(?:sunday|sun|ravivar|raviwar)\b|रविवार|ஞாயிறு)/gi],
  [1, /(?:\b(?:monday|mon|somvar|somwar)\b|सोमवार)/gi],
  [2, /(?:\b(?:tuesday|tue|tues|mangalvar|mangalwar)\b|मंगलवार)/gi],
  [3, /(?:\b(?:wednesday|wed|budhvar|budhwar)\b|बुधवार)/gi],
  [4, /(?:\b(?:thursday|thu|thur|thurs|guruvar|brihaspativar)\b|गुरुवार)/gi],
  [5, /(?:\b(?:friday|fri|shukravar|shukrawar)\b|शुक्रवार)/gi],
  [6, /(?:\b(?:saturday|sat|shanivar|shaniwar)\b|शनिवार)/gi],
];

const MONTH_INDEX: Record<string, number> = {
  jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
  may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8,
  sep: 9, sept: 9, september: 9, oct: 10, october: 10, nov: 11, november: 11, dec: 12, december: 12,
};

function isValidCalendarYmd(y: number, m: number, d: number): boolean {
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

function parseDemoDate(text: string, nowMs: number): ParsedDate {
  const today = getIstClockParts(nowMs);
  const normalized = transliterateIndicDigits(text || "");
  const lower = normalized.toLowerCase();

  const isoMatch = normalized.match(/(?<![a-z0-9-])(\d{4})-(\d{2})-(\d{2})(?![a-z0-9-])/);
  if (isoMatch) {
    const [y, m, d] = [Number(isoMatch[1]), Number(isoMatch[2]), Number(isoMatch[3])];
    if (!isValidCalendarYmd(y, m, d)) {
      return { dateIso: null, invalidOrOob: false, invalidCalendar: true, contrastive: false, alternativeDates: false };
    }
    const iso = `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const diff = diffDaysFromToday(iso, nowMs);
    const wd = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
    return { dateIso: iso, invalidOrOob: wd === 0 || diff < 0 || diff > 3, invalidCalendar: false, contrastive: false, alternativeDates: false };
  }

  const dmMatch = lower.match(
    /\b(\d{1,2})\s+(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\b/i
  );
  if (dmMatch) {
    const dayNum = Number(dmMatch[1]);
    const monNum = MONTH_INDEX[dmMatch[2].toLowerCase()];
    const yr = monNum === 1 && today.month === 12 ? today.year + 1 : today.year;
    if (!isValidCalendarYmd(yr, monNum, dayNum)) {
      return { dateIso: null, invalidOrOob: false, invalidCalendar: true, contrastive: false, alternativeDates: false };
    }
    const iso = `${yr}-${String(monNum).padStart(2, "0")}-${String(dayNum).padStart(2, "0")}`;
    const diff = diffDaysFromToday(iso, nowMs);
    const wd = new Date(Date.UTC(yr, monNum - 1, dayNum)).getUTCDay();
    return { dateIso: iso, invalidOrOob: wd === 0 || diff < 0 || diff > 3, invalidCalendar: false, contrastive: false, alternativeDates: false };
  }

  const spans: Array<{ start: number; end: number; iso: string; invalid: boolean }> = [];
  for (const [targetWd, rx] of WEEKDAY_SPECS) {
    for (const m of normalized.matchAll(rx)) {
      const sIdx = m.index ?? 0;
      let daysUntil = (targetWd - today.weekday + 7) % 7;
      if (daysUntil === 0 && /\bnext\b/i.test(lower.slice(Math.max(0, sIdx - 6), sIdx))) {
        daysUntil = 7;
      }
      const cand = addDaysIso(today.year, today.month, today.day, daysUntil);
      spans.push({ start: sIdx, end: sIdx + m[0].length, iso: cand.iso, invalid: cand.weekday === 0 || daysUntil > 3 });
    }
  }

  const relPatterns: Array<[RegExp, number]> = [
    [/\b(?:day\s+after\s+tomorrow|day\s+after|parso|prso|parson)\b|परसों|நாளை மறுநாள்/gi, 2],
    [/\b(?:tomorrow|tmmrw|tmrw|tmr|tomorow|kal|kl)\b|कल|நாளை/gi, 1],
    [/\b(?:today|tdy|aaj|aj)\b|आज|இன்று/gi, 0],
  ];
  for (const [rx, delta] of relPatterns) {
    for (const m of normalized.matchAll(rx)) {
      const sIdx = m.index ?? 0;
      const eIdx = sIdx + m[0].length;
      if (spans.some((x) => (sIdx >= x.start && sIdx < x.end) || (eIdx > x.start && eIdx <= x.end))) continue;
      const cand = addDaysIso(today.year, today.month, today.day, delta);
      spans.push({ start: sIdx, end: eIdx, iso: cand.iso, invalid: cand.weekday === 0 });
    }
  }

  spans.sort((a, b) => a.start - b.start);
  if (spans.length >= 2) {
    const first = spans[0];
    const last = spans[spans.length - 1];
    const between = lower.slice(first.end, last.start);
    if (/\b(?:nahi|nahin|mat|not|instead|rather|actually|balki)\b|नहीं|मत|வேண்டாம்/.test(between)) {
      return { dateIso: last.iso, invalidOrOob: last.invalid, invalidCalendar: false, contrastive: true, alternativeDates: false };
    }
    if (/\b(?:or|ya|either)\b|\/|या|அல்லது/.test(between) && first.iso !== last.iso) {
      return { dateIso: null, invalidOrOob: false, invalidCalendar: false, contrastive: false, alternativeDates: true };
    }
  }

  if (/\b(?:yesterday|yday)\b/i.test(lower)) {
    const past = addDaysIso(today.year, today.month, today.day, -1);
    return { dateIso: past.iso, invalidOrOob: true, invalidCalendar: false, contrastive: false, alternativeDates: false };
  }
  if (/\b(?:next\s+week|agle\s+hafte)\b/i.test(lower)) {
    const oob = addDaysIso(today.year, today.month, today.day, 7);
    return { dateIso: oob.iso, invalidOrOob: true, invalidCalendar: false, contrastive: false, alternativeDates: false };
  }
  if (spans.length >= 1) {
    return { dateIso: spans[0].iso, invalidOrOob: spans[0].invalid, invalidCalendar: false, contrastive: false, alternativeDates: false };
  }
  return { dateIso: null, invalidOrOob: false, invalidCalendar: false, contrastive: false, alternativeDates: false };
}

function makeDecision(
  lang: DemoLang,
  intent: string,
  proposedAction: string | null,
  status: "required_pending" | "received" | "not_required" | "duplicate_ignored",
  slot?: SlotType,
  extra?: Partial<DecisionExplanation>
): DecisionExplanation {
  return {
    language: lang,
    intent_detected: intent,
    decision_source: "rule",
    proposed_action: proposedAction,
    confirmation_status: status,
    validated_slot: slot ?? null,
    human_takeover_active: false,
    tms_sync_result: status === "received" ? "succeeded_demo" : "not_executed",
    duplicate_protection: status === "duplicate_ignored" ? "applied" : "not_needed",
    estimated_cost_inr: 0,
    ...extra,
  };
}

export function simulateDemoCustomerTurn(
  currentDetail: ConversationDetail,
  currentPending: DemoPendingPayload | null,
  customerText: string,
  nowMs: number = Date.now()
): DemoSimOutput {
  const nowIso = new Date(nowMs).toISOString();
  const detail = structuredClone(currentDetail);
  const nextMsgId = detail.messages.reduce((m, item) => Math.max(m, item.id), 100) + 1;

  if (detail.shipment.opted_out || detail.conversation.state === "opted_out") {
    return {
      updatedDetail: detail,
      updatedPending: currentPending,
      bannerText: "Customer is opted out (STOP); synthetic suppression active.",
      previewText: detail.messages[detail.messages.length - 1]?.text ?? "",
    };
  }

  if (detail.conversation.assigned_mode === "human" || detail.conversation.state === "human_active") {
    detail.messages.push({
      id: nextMsgId,
      sender: "customer",
      text: customerText,
      intent_detected: "human_mode_logged",
      resolution_source: null,
      created_at: nowIso,
    });
    return {
      updatedDetail: detail,
      updatedPending: currentPending,
      bannerText: "Human Takeover is active — AI auto-reply suppressed cleanly in Demo Mode.",
      previewText: customerText,
    };
  }

  const lang = detectDemoLanguage(customerText, detail.conversation.language);
  detail.conversation.language = lang;
  detail.messages.push({
    id: nextMsgId,
    sender: "customer",
    text: customerText,
    intent_detected: null,
    resolution_source: null,
    created_at: nowIso,
  });

  const lower = customerText.toLowerCase();
  const norm = normalizeTokenText(customerText);
  const istNow = getIstClockParts(nowMs);

  let replyText = "";
  let intent = "clarify";
  let nextPending: DemoPendingPayload | null = currentPending ? { ...currentPending } : null;
  let timelineEvent: TimelineEvent | null = null;

  const addLedger = (actionType: string, endpoint: string) => {
    detail.idempotency_records.push({
      id: detail.idempotency_records.length + 1,
      idempotency_key: `DEMO-SIM-${detail.shipment.awb}-${actionType}-${detail.idempotency_records.length + 1}`,
      action_type: actionType,
      endpoint: `${endpoint} (demo)`,
      status: "succeeded_demo",
      http_status: 200,
      attempt_count: 1,
      created_at: nowIso,
    });
  };

  // 1. Immediate STOP / Opt-Out
  if (
    /^\s*stop[\s!.,?]*$/i.test(customerText) ||
    /\b(?:stop\s+messag\w*|stop\s+sending|unsubscribe|opt[\s-]*out|band\s+karo|message\s+mat\s+bhejo)\b/i.test(lower) ||
    /बंद करो|मैसेज बंद|நிறுத்து/.test(customerText)
  ) {
    detail.shipment.opted_out = true;
    detail.shipment.status = "opted_out";
    detail.conversation.state = "resolved";
    detail.conversation.resolved_outcome = "opt_out";
    detail.conversation.pending_action = null;
    detail.conversation.resolved_at = nowIso;
    nextPending = null;
    intent = "opt_out";
    replyText =
      lang === "hi"
        ? "आपको ऑप्ट-आउट कर दिया गया है। इस शिपमेंट के लिए अब कोई संदेश नहीं भेजा जाएगा। (Demo)"
        : lang === "ta"
        ? "உங்கள் விருப்பப்படி இனி செய்திகள் அனுப்பப்படாது. (Demo)"
        : lang === "hinglish"
        ? "Aapko is shipment par ab koi message nahi bheja jayega (Demo STOP persisted)."
        : "You have been opted out. No further messages will be sent for this shipment (Demo).";
    addLedger("opt_out", `/v1/shipments/${detail.shipment.awb}/opt-out`);
    timelineEvent = {
      id: detail.timeline.length + 1,
      event_type: "opt_out_recorded",
      actor: "safety_guardrail",
      summary: "Demo local STOP persisted immediately.",
      metadata: { demo: true },
      created_at: nowIso,
    };
  }
  // 2. Human handoff request
  else if (
    /\b(?:human\s+agent|talk\s+to\s+(?:a\s+)?(?:human|agent|person|representative)|human\s+se\s+baat|agent\s+se\s+baat|connect\s+(?:me\s+)?to\s+(?:a\s+)?human)\b/i.test(lower) ||
    /एजेंट से बात|மனித உதவியாளர்/.test(customerText)
  ) {
    detail.conversation.assigned_mode = "human";
    detail.conversation.state = "human_active";
    intent = "human_request";
    replyText =
      lang === "hinglish"
        ? "Maine aapki chat humari human operations team ko transfer kar di hai (Demo)."
        : "I have transferred your conversation to our human operations desk (Demo).";
    timelineEvent = {
      id: detail.timeline.length + 1,
      event_type: "human_requested",
      actor: "customer",
      summary: "Customer requested human operator takeover (Demo).",
      metadata: null,
      created_at: nowIso,
    };
  }
  // 3. No-promise / Discount & Off-topic guardrails
  else if (
    /\b(?:discount|refund|free\s+delivery|free\s+shipping|cashback|coupon|sasta|chhoot|choot)\b/i.test(lower) ||
    /छूट|रिफंड|தள்ளுபடி/.test(customerText)
  ) {
    intent = "no_promise_guard";
    replyText =
      lang === "hinglish"
        ? "Delivery support discount ya refund offer nahi kar sakta. Kya aap delivery slot, address update, ya online payment chahenge?"
        : "Delivery support cannot offer discounts or refunds. Would you like to schedule delivery, update address, or pay online?";
  } else if (
    /\b(?:cricket|ipl|weather|mausam|joke|recommend)\b/i.test(lower)
  ) {
    intent = "off_topic_redirect";
    replyText =
      lang === "hinglish"
        ? "Main sirf aapki pending delivery resolve karne mein help kar sakta hoon. Kya aap re-attempt, address update, ya prepaid link chahenge?"
        : "I can only assist with your pending shipment delivery. Please share a preferred slot, address update, or payment preference.";
  }
  // 4. Duplicate confirmation protection on already resolved threads
  else if (
    detail.conversation.state === "resolved" &&
    AFFIRMATIVE_EXACT.has(norm)
  ) {
    intent = "duplicate_confirmation_ignored";
    const outcome = detail.conversation.resolved_outcome ?? "delivery";
    replyText =
      lang === "hinglish"
        ? `Aapka ${outcome} update pehle hi confirm ho chuka hai. Koi duplicate action nahi bana (Demo).`
        : `Your ${outcome} update is already confirmed and recorded. No duplicate action was created (Demo).`;
    timelineEvent = {
      id: detail.timeline.length + 1,
      event_type: "duplicate_confirmation_ignored",
      actor: "safety_guardrail",
      summary: `Duplicate confirmation ignored safely for ${outcome}.`,
      metadata: null,
      created_at: nowIso,
    };
  } else {
    const parsedTime = parseDemoTime(customerText);
    const parsedDate = parseDemoDate(customerText, nowMs);
    const hasAmbiguityWord =
      /\b(?:maybe|perhaps|not\s+sure|unsure|confused|shayad)\b|शायद|நிச்சயமில்லை|\?/.test(lower) ||
      parsedTime.alternativeChoice ||
      parsedDate.alternativeDates;
    const hasPrepaid = /\b(?:pay\s+online|online\s+pay|online\s+payment|upi|payment\s+link|prepaid|prepiad)\b|ऑनलाइन|ஆன்லைன்/.test(lower);
    const hasRto =
      !/\b(?:don't|dont|do\s+not|not|nahi|mat)\s+(?:cancel|rto)\b|cancel\s+(?:nahi|mat)/i.test(lower) &&
      /\b(?:cancel\s+(?:it|order|my\s+order|the\s+order|karo|kar\s*do)|return\s+it|send\s+back|rto|wapas\s+bhej|wapas\s+le\s+jao|order\s+nahi\s+chahiye)\b|रद्द|திருப்பி/.test(lower);
    const hasAddrKeyword =
      (/\b(?:address|house\s+no|flat|plot|sector|road|street|lane|colony|nagar|landmark|pincode|pin\s+code|change\s+address|naya\s+pata)\b|पता|முகவரி/.test(lower) ||
        (/\bpata\b/i.test(lower) && !/\b(?:pata\s+nahi|nahi\s+pata|kya\s+pata)\b/i.test(lower)));
    const pinTokens = customerText.match(/\b(\d{5,6})\b/g) ?? [];
    const hasExplicitNegation =
      hasExactWord(norm, NEGATIVE_EXACT) ||
      /\b(?:mat\s+bhejna|nahi\s+rahunga|do\s+not\s+send|don't\s+send|shaam\s+nahi|subah\s+nahi)\b/i.test(lower);

    // 5. Pending confirmation resolution (STRICT token match, reference actual pending_action!)
    if (
      detail.conversation.state === "awaiting_confirmation" &&
      detail.conversation.pending_action &&
      !hasPrepaid &&
      !hasRto &&
      !hasAddrKeyword &&
      !parsedTime.alternativeChoice &&
      !parsedDate.alternativeDates &&
      !parsedTime.unsupportedTime &&
      !parsedTime.ambiguousHour &&
      parsedTime.slot === null &&
      parsedDate.dateIso === null &&
      !hasAmbiguityWord &&
      !hasExplicitNegation &&
      AFFIRMATIVE_EXACT.has(norm)
    ) {
      const action = detail.conversation.pending_action;
      detail.conversation.state = "resolved";
      detail.conversation.resolved_outcome = action;
      detail.conversation.pending_action = null;
      detail.conversation.resolved_at = nowIso;
      if (action === "reattempt") {
        detail.shipment.status = "reattempt_scheduled";
        const dStr = nextPending?.date || addDaysIso(istNow.year, istNow.month, istNow.day, 1).iso;
        const sStr = nextPending?.slot || "evening";
        addLedger("reattempt", `/v1/shipments/${detail.shipment.awb}/reattempt`);
        replyText =
          lang === "hinglish"
            ? `Done! Aapka reattempt update confirm ho gaya hai (${dStr} ${sStr}). Dhanyavaad! (Demo)`
            : lang === "hi"
            ? `पुष्टि हो गई! आपका reattempt अनुरोध अपडेट कर दिया गया है (${dStr} ${sStr})। धन्यवाद! (Demo)`
            : `Confirmed! Your reattempt request is updated (${dStr} ${sStr}). No live TMS write made.`;
      } else if (action === "prepaid") {
        detail.shipment.status = "prepaid_link_sent";
        detail.shipment.payment_mode = "prepaid_pending";
        addLedger("prepaid", `/v1/shipments/${detail.shipment.awb}/payment-mode`);
        replyText =
          lang === "hinglish"
            ? "Done! Aapka online prepaid payment link confirm aur generate kar diya gaya hai (Demo)."
            : "Confirmed! Your online prepaid payment link request has been processed (Demo).";
      } else if (action === "address_update") {
        detail.shipment.status = "address_updated";
        if (nextPending?.pincode) detail.shipment.pincode = nextPending.pincode;
        addLedger("address_update", `/v1/shipments/${detail.shipment.awb}/address`);
        replyText = `Confirmed! Your delivery address update (pincode ${nextPending?.pincode ?? detail.shipment.pincode}) has been recorded (Demo).`;
      } else {
        detail.shipment.status = "rto_confirmed";
        addLedger("rto", `/v1/shipments/${detail.shipment.awb}/rto`);
        replyText = "Confirmed! Your order return (RTO) request has been recorded (Demo).";
      }
      intent = `${action}_confirmed`;
      nextPending = null;
      timelineEvent = {
        id: detail.timeline.length + 1,
        event_type: `${action}_executed_demo`,
        actor: "demo_tms_simulator",
        summary: `Simulated idempotent ${action} write-back after explicit customer confirmation.`,
        metadata: { action },
        created_at: nowIso,
      };
    }
    // 6. Explicit rejection/negation without valid replacement -> clear confirmation, zero execution
    else if (
      (hasExplicitNegation || NEGATIVE_EXACT.has(norm)) &&
      !hasRto &&
      !hasPrepaid &&
      !parsedTime.contrastive &&
      !parsedDate.contrastive &&
      parsedDate.dateIso === null &&
      parsedTime.slot === null
    ) {
      detail.conversation.state = "awaiting_reply";
      detail.conversation.pending_action = null;
      nextPending = null;
      intent = "negation_guard";
      replyText =
        lang === "hinglish"
          ? "Samajh gaya — koi booking nahi ki gayi hai. Kis din aur kis slot (subah/dopahar/shaam) mein delivery chahiye?"
          : "Understood — nothing was booked. Which day (Mon–Sat, within 3 days) and slot (morning/afternoon/evening) works better?";
    }
    // 7. Invalid calendar or multiple alternatives -> safe clarification, never guess
    else if (parsedDate.invalidCalendar) {
      intent = "invalid_calendar_date";
      replyText = "That calendar date does not look valid. Please choose an eligible day between today and +3 days (Mon–Sat).";
    } else if (hasAmbiguityWord && !parsedTime.contrastive && !parsedDate.contrastive) {
      intent = parsedTime.alternativeChoice || parsedDate.alternativeDates ? "clarify_multiple_alternatives" : "clarify_uncertainty";
      replyText = parsedTime.alternativeChoice
        ? `You mentioned multiple times (${parsedTime.exactLabel}). Please clarify one exact slot (morning, afternoon, or evening).`
        : parsedDate.alternativeDates
        ? "You mentioned multiple day options. Please clarify which single day works best (today to +3 days, Mon–Sat)."
        : "I won't schedule anything until you're sure. Please reply with your confirmed day/slot, address update, or payment option.";
    }
    // 8. Unsupported midnight/late-night hours
    else if (parsedTime.unsupportedTime) {
      const targetD = parsedDate.dateIso
        ? (parsedDate.invalidOrOob ? null : parsedDate.dateIso)
        : detail.conversation.state === "awaiting_slot" || detail.conversation.state === "awaiting_confirmation"
        ? currentPending?.date ?? null
        : null;
      if (targetD) {
        detail.conversation.state = "awaiting_slot";
        detail.conversation.pending_action = "reattempt";
        nextPending = { date: targetD };
        replyText = `Midnight / late-night delivery (${parsedTime.exactLabel}) is unavailable. Which daytime slot works on ${targetD}: morning, afternoon, or evening?`;
      } else {
        detail.conversation.state = "awaiting_reply";
        detail.conversation.pending_action = null;
        nextPending = null;
        replyText = `Midnight / late-night delivery (${parsedTime.exactLabel}) is unavailable. Please share an eligible day (Mon–Sat) and morning/afternoon/evening slot.`;
      }
      intent = "unsupported_time";
    }
    // 9. Pincode / Address Update flow
    else if (hasAddrKeyword || (detail.conversation.state === "awaiting_pincode" && pinTokens.length > 0)) {
      const pin = pinTokens[pinTokens.length - 1] ?? "";
      if (!/^\d{6}$/.test(pin) || pin === "000000" || pin === "999999") {
        detail.conversation.state = "awaiting_pincode";
        detail.conversation.pending_action = "address_update";
        nextPending = { line1: customerText, city: detail.shipment.city ?? undefined };
        intent = pin ? "address_pincode_rejected" : "request_new_address";
        replyText = pin
          ? `Pincode '${pin}' is invalid or unserviceable. Please send a valid serviceable 6-digit pincode (e.g. 411021).`
          : "Please share your complete new street address, landmark, and 6-digit pincode.";
      } else {
        detail.conversation.state = "awaiting_confirmation";
        detail.conversation.pending_action = "address_update";
        nextPending = { line1: customerText, city: detail.shipment.city ?? undefined, pincode: pin };
        intent = "address_update";
        replyText = `Please confirm: update delivery address for ${detail.shipment.awb} to pincode ${pin}? Reply 'Yes' to confirm.`;
      }
    } else if (pinTokens.length > 0 && /^\d{5}$/.test(pinTokens[0] ?? "")) {
      intent = "pincode_validation_guard";
      replyText = "Pincode must be 6 digits (for example 411021). Please enter a valid 6-digit pincode.";
    }
    // 10. Prepaid intent
    else if (hasPrepaid) {
      detail.conversation.state = "awaiting_confirmation";
      detail.conversation.pending_action = "prepaid";
      nextPending = { mode: "prepaid" };
      intent = "prepaid";
      replyText = "Shall we send an online prepaid payment link for this demo order? Reply 'Yes' to confirm.";
    }
    // 11. RTO intent
    else if (hasRto) {
      detail.conversation.state = "awaiting_confirmation";
      detail.conversation.pending_action = "rto";
      nextPending = { reason: "customer_requested_return" };
      intent = "rto";
      replyText = "Please confirm: do you want to cancel and return this shipment (RTO)? Reply 'Yes' to confirm.";
    }
    // 12. Reattempt scheduling / correction (honors exact IST date, slot, minute clock, Sunday rules)
    else if (parsedDate.dateIso !== null || parsedTime.slot !== null || parsedTime.ambiguousHour) {
      const targetIso =
        parsedDate.dateIso ??
        (detail.conversation.state === "awaiting_slot" || detail.conversation.state === "awaiting_confirmation"
          ? currentPending?.date ?? null
          : null) ??
        nearestValidIstDate(addDaysIso(istNow.year, istNow.month, istNow.day, 1).iso, nowMs);
      const effectiveSlot: SlotType | null = parsedTime.ambiguousHour
        ? null
        : parsedTime.slot ??
          (detail.conversation.state === "awaiting_confirmation" && parsedDate.dateIso ? currentPending?.slot ?? null : null);

      const isElapsedToday =
        !parsedDate.invalidOrOob &&
        targetIso === istNow.dateStr &&
        parsedTime.hour24 !== null &&
        (istNow.hour > parsedTime.hour24 || (istNow.hour === parsedTime.hour24 && istNow.minute >= parsedTime.minute));

      if (parsedDate.invalidOrOob) {
        const baseFallback =
          targetIso < istNow.dateStr
            ? addDaysIso(istNow.year, istNow.month, istNow.day, 1).iso
            : targetIso;
        const altIso = nearestValidIstDate(baseFallback, nowMs);
        const altSlot = effectiveSlot ?? "morning";
        detail.conversation.state = "awaiting_confirmation";
        detail.conversation.pending_action = "reattempt";
        nextPending = { date: altIso, slot: altSlot };
        intent = "sunday_or_range_suggestion";
        replyText =
          lang === "hinglish"
            ? `Sunday ko delivery band rehti hai ya date +3 din se bahar hai. Kya ${altIso} (${altSlot}) schedule kar dein? Confirm karne ke liye 'Haan' likhein.`
            : `Deliveries are unavailable on Sundays and must be within +3 days. Shall we schedule ${altIso} (${altSlot}) instead? Reply 'Yes' to confirm.`;
      } else if (isElapsedToday) {
        detail.conversation.state = "awaiting_slot";
        detail.conversation.pending_action = "reattempt";
        nextPending = { date: targetIso };
        intent = "elapsed_slot_today";
        replyText =
          effectiveSlot === "evening"
            ? `Aaj ka ${parsedTime.exactLabel} (evening) time (${targetIso}) nikal chuka hai. Kal morning, afternoon, ya evening mein se kaunsa slot theek rahega?`
            : `Today's ${parsedTime.exactLabel} window (${targetIso}) has already passed. Would you like today evening or tomorrow?`;
      } else if (!effectiveSlot) {
        detail.conversation.state = "awaiting_slot";
        detail.conversation.pending_action = "reattempt";
        nextPending = { date: targetIso };
        intent = parsedTime.ambiguousHour ? "clarify_ambiguous_hour" : "ask_slot_for_date";
        replyText = parsedTime.ambiguousHour && parsedTime.exactLabel
          ? `For ${targetIso}, did you mean ${parsedTime.exactLabel} in the morning or evening?`
          : `${targetIso} ke liye kaunsa slot theek rahega — morning, afternoon, ya evening?`;
      } else if (!parsedDate.dateIso && detail.conversation.state !== "awaiting_slot" && detail.conversation.state !== "awaiting_confirmation") {
        detail.conversation.state = "awaiting_date";
        detail.conversation.pending_action = "reattempt";
        nextPending = { slot: effectiveSlot };
        intent = "ask_date_for_slot";
        replyText = `Got it (${effectiveSlot} slot). Which day works best (today to +3 days, Mon–Sat)?`;
      } else {
        detail.conversation.state = "awaiting_confirmation";
        detail.conversation.pending_action = "reattempt";
        nextPending = { date: targetIso, slot: effectiveSlot };
        intent = "reattempt";
        replyText = parsedTime.exactLabel
          ? lang === "hinglish"
            ? `Aap ${targetIso} ${effectiveSlot} (${parsedTime.exactLabel}) chahte hain. Exact time guarantee nahi kar sakte, lekin ${effectiveSlot} slot schedule kar sakte hain. Confirm karein? Reply 'Haan'.`
            : `You requested ${parsedTime.exactLabel}. Exact minute isn't guaranteed, but we can schedule ${targetIso} (${effectiveSlot} slot). Reply 'Yes' to confirm.`
          : lang === "hinglish"
          ? `Kya hum ${targetIso} (${effectiveSlot} slot) par reattempt confirm karein? Reply 'Haan' ya 'Yes'.`
          : `Shall we confirm delivery reattempt on ${targetIso} (${effectiveSlot} slot)? Reply 'Yes' to confirm.`;
      }
    }
    // 13. Fallback clarification (never default everything to tomorrow evening!)
    else {
      intent = "clarify_delivery";
      replyText =
        lang === "hinglish"
          ? "Please batayein kya aap delivery reschedule (din aur subah/dopahar/shaam), address update, online payment, ya cancel chahte hain?"
          : "Please let me know if you want to reschedule delivery (day + morning/afternoon/evening), update address with 6-digit pincode, pay online, or cancel.";
    }
  }

  detail.messages.push({
    id: nextMsgId + 1,
    sender: "agent",
    text: replyText,
    intent_detected: intent,
    resolution_source: "rule",
    created_at: new Date(nowMs + 10).toISOString(),
    decision_explanation: makeDecision(
      lang,
      intent,
      detail.conversation.pending_action || detail.conversation.resolved_outcome || intent,
      detail.conversation.state === "resolved"
        ? intent === "duplicate_confirmation_ignored"
          ? "duplicate_ignored"
          : "received"
        : detail.conversation.state === "awaiting_confirmation"
        ? "required_pending"
        : "not_required",
      nextPending?.slot
    ),
  });

  if (timelineEvent) {
    detail.timeline.unshift(timelineEvent);
  }

  return {
    updatedDetail: detail,
    updatedPending: nextPending,
    previewText: replyText,
  };
}
