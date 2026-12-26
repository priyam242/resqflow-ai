import React, { useState } from "react";
import { FlaskConical, ChevronDown, ChevronUp, Sparkles } from "lucide-react";

interface SandboxDrawerProps {
  busy: boolean;
  onBootstrapSandbox: () => void;
}


export const SandboxDrawer: React.FC<SandboxDrawerProps> = ({
  busy,
  onBootstrapSandbox,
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

        </div>
      )}
    </div>
  );
};
