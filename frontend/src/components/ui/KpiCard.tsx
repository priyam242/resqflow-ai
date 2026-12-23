import React from "react";
import { Info } from "lucide-react";

interface KpiCardProps {
  title: string;
  value: string | number;
  unit?: string;
  subtitle?: string;
  tooltip?: string;
  icon: React.ComponentType<{ className?: string }>;
  accentClass?: string;
}

export const KpiCard: React.FC<KpiCardProps> = ({
  title,
  value,
  unit,
  subtitle,
  tooltip,
  icon: Icon,
  accentClass = "text-indigo-600 dark:text-indigo-400",
}) => (
  <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm transition-colors dark:border-slate-800 dark:bg-slate-900">
    <div className="flex items-start justify-between gap-2">
      <div className="flex items-center gap-1.5 min-w-0">
        <span className="text-xs font-medium leading-4 text-slate-500 dark:text-slate-400">
          {title}
        </span>
        {tooltip && (
          <span
            title={tooltip}
            aria-label={tooltip}
            className="inline-flex cursor-help text-slate-400 hover:text-slate-600 dark:text-slate-500 dark:hover:text-slate-300"
          >
            <Info className="h-3.5 w-3.5" />
          </span>
        )}
      </div>
      <div className="rounded-lg bg-slate-50 p-1.5 dark:bg-slate-800">
        <Icon className={`h-4 w-4 ${accentClass}`} />
      </div>
    </div>

    <div className="mt-2.5 flex items-baseline gap-1.5">
      <span className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">
        {value}
      </span>
      {unit && (
        <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
          {unit}
        </span>
      )}
    </div>

    {subtitle && (
      <p className="mt-1.5 truncate text-[11px] text-slate-500 dark:text-slate-400">
        {subtitle}
      </p>
    )}
  </div>
);
