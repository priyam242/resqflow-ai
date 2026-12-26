import { useState } from "react";
import type { CustomerSelection } from "../../types";

// ISO days calculated from the Indian business date, independent of browser timezone.
function deliveryDays() {
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
  const days = [];
  for (let offset = 1; offset <= 3; offset++) {
    const d = new Date(Date.parse(today + "T00:00:00Z") + offset * 86400000);
    if (d.getUTCDay() === 0) continue;
    days.push({ value: d.toISOString().slice(0, 10), label: d.toLocaleDateString("en-GB",
      { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" }) });
  }
  return days;
}

const chip = "inline-flex min-h-9 items-center justify-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 disabled:opacity-50";
const neutral = chip + " border-slate-200 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800";
const primary = chip + " border-indigo-600 bg-indigo-600 text-white hover:bg-indigo-700";
const danger = chip + " border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-200";
const copy = {
  en: ["Choose an action","Reschedule delivery","Pay online","Address help · agent","Talk to an agent","Cancel order","Stop notifications","Continue","Date (IST)","Time","Morning","Afternoon","Evening","Confirm","Go back","Notifications stopped"],
  hi: ["विकल्प चुनें","डिलीवरी बदलें","ऑनलाइन भुगतान","पते के लिए मदद लें","एजेंट से बात करें","ऑर्डर रद्द करें","सूचनाएं बंद करें","आगे बढ़ें","दिन (IST)","समय","सुबह","दोपहर","शाम","पुष्टि करें","वापस जाएँ","सूचनाएं बंद हैं"],
  hinglish: ["Option chunein","Delivery badlein","Online pay karein","Address ki help lein","Agent se baat karein","Order cancel karein","Messages band karein","Aage badhein","Din (IST)","Samay","Subah","Dopahar","Shaam","Confirm karein","Wapas","Messages band hain"],
  ta: ["தேர்வு செய்யவும்","விநியோகத்தை மாற்று","இணையத்தில் செலுத்து","முகவரி உதவி","முகவரிடம் பேசு","ஆர்டரை ரத்து செய்","அறிவிப்புகளை நிறுத்து","தொடரவும்","தேதி (IST)","நேரம்","காலை","மதியம்","மாலை","உறுதி செய்","பின்செல்","அறிவிப்புகள் நிறுத்தப்பட்டன"],
};
const choices = ["schedule","prepaid","address","agent","return","stop"] as const;
export function QuickReplies({ pending, send, disabled, revision, language, inactive, optedOut }: {
  pending: string | null; send: (selection: CustomerSelection) => void; disabled: boolean;
  revision?: number; language: string | null; inactive: boolean; optedOut: boolean;
}) {
  const [choice, choose] = useState<typeof choices[number] | "">("");
  const [day, setDay] = useState("");
  const [slot, setSlot] = useState("");
  const t = copy[language as keyof typeof copy] ?? copy.en;
  if (optedOut) return <p role="status">{t[15]}</p>;
  if (revision == null) return <p role="status">Refresh to load customer options.</p>;
  const target = pending && !inactive ? pending : null;
  const label = target && ({rto:t[5], reattempt:t[1], prepaid:t[2], address_update:({hi:"पता बदलें",ta:"முகவரி மாற்றம்",hinglish:"Address badlein"} as Record<string,string>)[language ?? ""] ?? "Update address"} as Record<string,string>)[target];
  const days = deliveryDays();
  const valid = choice && (choice !== "schedule" || (days.some(d => d.value === day) && slot));
  const caption = ({hi:"ग्राहक का जवाब",ta:"வாடிக்கையாளர் பதில்",hinglish:"Customer ka jawab"} as Record<string,string>)[language ?? ""] ?? "Customer reply";
  const legend = <legend className="mb-1 text-xs font-semibold text-slate-600 dark:text-slate-300">{caption} · Simulation</legend>;
  if (target || inactive) return <fieldset aria-label="Customer options" disabled={disabled} className="min-w-0">
    {legend}
    {choice !== "stop" ? <div className="flex flex-wrap items-center gap-1.5">
      {target && label && <button type="button" className={target === "rto" ? danger : primary}
        onClick={() => send({choice:"accept",target,revision})}>{t[13]} · {label}</button>}
      {target && <button type="button" className={neutral} onClick={() => send({choice:"decline",target,revision})}>{t[14]}</button>}
      {target && <button type="button" className={neutral} onClick={() => send({choice:"agent",revision})}>{t[4]}</button>}
      <button type="button" className={neutral} onClick={() => choose("stop")}>{t[6]}</button>
    </div> : <div className="mt-2 flex flex-wrap gap-1.5">
      <button type="button" className={danger} onClick={() => send({choice:"stop",revision})}>{t[13]} · {t[6]}</button>
      <button type="button" className={neutral} onClick={() => choose("")}>{t[14]}</button>
    </div>}
  </fieldset>;
  return <fieldset aria-label="Customer options" disabled={disabled} className="min-w-0">
    {legend}
    <div className="flex flex-wrap items-center gap-1">
      <select aria-label="Customer action" className={neutral+" min-w-0 max-w-full flex-1 basis-36"} value={choice}
        onChange={e => { choose(e.target.value as typeof choice); setDay(""); setSlot(""); }}>
        <option value="">{t[0]}</option>
        {choices.map((c,i) =>
          <option key={c} value={c}>{t[i+1]}</option>)}
      </select>
      {choice === "schedule" && <>
        <select aria-label="Delivery date (IST)" className={neutral} value={day} onChange={e => setDay(e.target.value)}>
          <option value="">{t[8]}</option>
          {days.map(d => <option key={d.value} value={d.value}>{d.label}</option>)}
        </select>
        <select aria-label="Delivery slot" className={neutral} value={slot} onChange={e => setSlot(e.target.value)}>
          <option value="">{t[9]}</option>
          {["morning","afternoon","evening"].map((s,i) => <option key={s} value={s}>{t[10+i]}</option>)}
        </select>
      </>}
      {choice && <button type="button" className={choice === "stop" ? danger : primary} disabled={!valid}
        onClick={() => send({choice,revision,...(choice === "schedule" ? {day,slot} : {})})}>
        {choice === "stop" ? t[6] : t[7]}</button>}
    </div>
  </fieldset>;
}
