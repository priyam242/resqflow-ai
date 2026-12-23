import React, { useState } from "react";
import { FlaskConical, ChevronDown, ChevronUp, Sparkles } from "lucide-react";

interface SandboxDrawerProps {
  hasSelectedConversation: boolean;
  busy: boolean;
  onBootstrapSandbox: () => void;
  onSendSimulatedCustomerReply: (text: string) => void;
}

const PRESET_TURNS: Array<{ label: string; lang: string; text: string }> = [
  { label: "Hindi Reattempt", lang: "hi", text: "कल शाम को डिलीवरी कर देना।" },
  { label: "Confirm (Hindi)", lang: "hi", text: "हाँ, पक्का कर दो।" },
  { label: "Hinglish 5-Digit Pin", lang: "hinglish", text: "Address galat hai, 24 Park Lane Near Temple 41102" },
  { label: "Valid 6-Digit Pin", lang: "en", text: "411021" },
  { label: "Confirm (Hinglish)", lang: "hinglish", text: "Haan sahi hai" },
  { label: "Tamil Prepaid", lang: "ta", text: "ஆன்லைனில் செலுத்தலாமா" },
  { label: "Ask Discount", lang: "en", text: "Give me 20% discount first" },
  { label: "STOP Opt-Out", lang: "en", text: "STOP" },
];

export const SandboxDrawer: React.FC<SandboxDrawerProps> = ({
  hasSelectedConversation,
  busy,
  onBootstrapSandbox,
  onSendSimulatedCustomerReply,
}) => {
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-xl border border-amber-200/80 bg-amber-50/50 dark:border-amber-900/50 dark:bg-amber-950/20">
      <button
        type="button"
        onClick={() => setOpen((p) => !p)}
        className="flex w-full items-center justify-between gap-2 px-3.5 py-2 text-left"
        aria-expanded={open}
      >
        <div className="flex items-center gap-2">
          <FlaskConical className="h-3.5 w-3.5 text-amber-700 dark:text-amber-400" />
          <span className="text-xs font-semibold text-amber-950 dark:text-amber-200">
            Sandbox Demo Tools
          </span>
          <span className="hidden rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-900/60 dark:text-amber-200 sm:inline">
            Simulated customer inputs · Never contacts real customers
          </span>
        </div>
        {open ? (
          <ChevronUp className="h-3.5 w-3.5 text-amber-700 dark:text-amber-400" />
        ) : (
          <ChevronDown className="h-3.5 w-3.5 text-amber-700 dark:text-amber-400" />
        )}
      </button>

      {open && (
        <div className="space-y-2.5 border-t border-amber-200/70 px-3.5 py-2.5 dark:border-amber-900/40">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-amber-900/80 dark:text-amber-300">
              Load synthetic NDR test shipments into the active sandbox queue:
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={onBootstrapSandbox}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F172A] px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-indigo-600 dark:hover:bg-indigo-500"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Spawn Sandbox NDRs
            </button>
          </div>

          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-amber-900/80 dark:text-amber-300">
              Quick simulated customer replies (active thread):
            </div>
            <div className="flex flex-wrap gap-1.5">
              {PRESET_TURNS.map((chip) => (
                <button
                  key={chip.label}
                  type="button"
                  disabled={busy || !hasSelectedConversation}
                  onClick={() => onSendSimulatedCustomerReply(chip.text)}
                  title={`Simulate ${chip.lang} customer message: ${chip.text}`}
                  className="rounded-md border border-amber-300/80 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-45 dark:border-amber-800/60 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                >
                  {chip.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
