import React, { useEffect, useState } from "react";
import { CheckCircle2, Save, SlidersHorizontal } from "lucide-react";
import type { BrandPolicy } from "../types";
import { formatLanguageLabel } from "../utils/labels";
import { Badge } from "../components/ui/Badge";

interface BrandPoliciesPageProps {
  brands: BrandPolicy[];
  busy: boolean;
  onSaveBrand: (brand: string, body: Omit<BrandPolicy, "brand">) => Promise<void>;
}

const AVAILABLE_LANGUAGES = ["en", "hi", "hinglish", "ta"] as const;
const AVAILABLE_ACTIONS = [
  { id: "reattempt", label: "Schedule Reattempt" },
  { id: "address_update", label: "Update Address" },
  { id: "prepaid", label: "Switch to Prepaid" },
  { id: "rto", label: "Confirm RTO Return" },
] as const;

export const BrandPoliciesPage: React.FC<BrandPoliciesPageProps> = ({
  brands,
  busy,
  onSaveBrand,
}) => {
  const [brandName, setBrandName] = useState("UrbanCraft");
  const [tone, setTone] = useState("helpful_concise");
  const [selectedLangs, setSelectedLangs] = useState<string[]>(["en", "hi", "hinglish", "ta"]);
  const [selectedActions, setSelectedActions] = useState<string[]>([
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
  ]);
  const [savedNote, setSavedNote] = useState<string | null>(null);

  useEffect(() => {
    if (!savedNote) return;
    const t = window.setTimeout(() => setSavedNote(null), 5000);
    return () => window.clearTimeout(t);
  }, [savedNote]);

  const toggleItem = (list: string[], value: string, setter: (next: string[]) => void) => {
    if (list.includes(value)) {
      if (list.length === 1) return;
      setter(list.filter((i) => i !== value));
    } else {
      setter([...list, value]);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedName = brandName.trim();
    if (!cleanedName) return;
    setSavedNote(null);
    await onSaveBrand(cleanedName, {
      tone,
      allowed_actions: selectedActions,
      languages: selectedLangs,
    });
    setSavedNote(`Policy saved for ${cleanedName}.`);
  };

  const loadExistingPolicy = (bp: BrandPolicy) => {
    setBrandName(bp.brand);
    setTone(bp.tone);
    setSelectedLangs(bp.languages.length ? bp.languages : ["en"]);
    setSelectedActions(bp.allowed_actions.length ? bp.allowed_actions : ["reattempt"]);
    setSavedNote(null);
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-5">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Configure Brand Recovery Policy
          </h2>
        </div>
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          Control allowed recovery actions, customer languages, and response tone per merchant
          brand.
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <div>
            <label
              htmlFor="brand-name-input"
              className="block text-xs font-medium text-slate-700 dark:text-slate-300"
            >
              Brand Name
            </label>
            <input
              id="brand-name-input"
              type="text"
              required
              value={brandName}
              onChange={(e) => setBrandName(e.target.value)}
              placeholder="e.g. UrbanCraft"
              className="mt-1.5 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="brand-tone-select"
              className="block text-xs font-medium text-slate-700 dark:text-slate-300"
            >
              Messaging Tone
            </label>
            <select
              id="brand-tone-select"
              value={tone}
              onChange={(e) => setTone(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-white"
            >
              <option value="helpful_concise">Helpful & Concise (Default)</option>
              <option value="formal_polite">Formal & Polite</option>
              <option value="warm_empathetic">Warm & Empathetic</option>
            </select>
          </div>

          <div>
            <span className="block text-xs font-medium text-slate-700 dark:text-slate-300">
              Supported Languages
            </span>
            <div className="mt-2 flex flex-wrap gap-2">
              {AVAILABLE_LANGUAGES.map((lang) => {
                const active = selectedLangs.includes(lang);
                return (
                  <button
                    key={lang}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleItem(selectedLangs, lang, setSelectedLangs)}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                      active
                        ? "border-indigo-600 bg-indigo-50 text-indigo-700 dark:border-indigo-500 dark:bg-indigo-950/40 dark:text-indigo-300"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    }`}
                  >
                    {formatLanguageLabel(lang)}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <span className="block text-xs font-medium text-slate-700 dark:text-slate-300">
              Permitted Recovery Actions
            </span>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {AVAILABLE_ACTIONS.map((act) => {
                const checked = selectedActions.includes(act.id);
                return (
                  <label
                    key={act.id}
                    className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-800/50 dark:text-slate-200"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        toggleItem(selectedActions, act.id, setSelectedActions)
                      }
                      className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                    />
                    <span>{act.label}</span>
                  </label>
                );
              })}
            </div>
          </div>

          {savedNote && (
            <div className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-800 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{savedNote}</span>
            </div>
          )}

          <button
            type="submit"
            disabled={busy || !brandName.trim()}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#0F172A] px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-indigo-600 dark:hover:bg-indigo-500"
          >
            <Save className="h-3.5 w-3.5" />
            <span>Save Brand Policy</span>
          </button>
        </form>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-7">
        <div className="flex items-center justify-between border-b border-slate-100 pb-3 dark:border-slate-800">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Saved Brand Policies ({brands.length})
          </h2>
          <span className="text-[11px] text-slate-400">Click policy to edit</span>
        </div>

        <div className="mt-4 space-y-3">
          {brands.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
              No custom brand overrides saved yet. All brands default to allowing all 4 recovery
              actions and 4 languages.
            </div>
          ) : (
            brands.map((bp) => (
              <button
                key={bp.brand}
                type="button"
                onClick={() => loadExistingPolicy(bp)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-left transition hover:border-indigo-300 hover:bg-white dark:border-slate-800 dark:bg-slate-800/40 dark:hover:border-indigo-700"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    {bp.brand}
                  </span>
                  <Badge tone="neutral">{bp.tone.replace(/_/g, " ")}</Badge>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {bp.languages.map((l) => (
                    <Badge key={l} tone="indigo">
                      {formatLanguageLabel(l)}
                    </Badge>
                  ))}
                  {bp.allowed_actions.map((a) => (
                    <Badge key={a} tone="emerald">
                      {a.replace(/_/g, " ")}
                    </Badge>
                  ))}
                </div>
              </button>
            ))
          )}
        </div>
      </section>
    </div>
  );
};
