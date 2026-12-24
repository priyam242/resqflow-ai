import React, { useState } from "react";
import type { OpsMetrics } from "../../types";
import { SOURCE_BADGE, formatLanguageLabel, formatReasonLabel } from "../../utils/labels";

interface ChartSegment {
  key: string;
  label: string;
  value: number;
  color: string;
}

const STATUS_COLORS: Record<string, string> = {
  open: "#64748b",
  reattempt_scheduled: "#10b981",
  address_updated: "#4f46e5",
  prepaid_link_sent: "#0ea5e9",
  rto_confirmed: "#ef4444",
  opted_out: "#f59e0b",
  opted_out_sync_pending: "#f97316",
};

const LANG_COLORS: Record<string, string> = {
  en: "#4f46e5",
  hi: "#10b981",
  hinglish: "#0ea5e9",
  ta: "#8b5cf6",
};

export const ShipmentStatusDonut: React.FC<{
  breakdown: Record<string, number>;
}> = ({ breakdown }) => {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const segments: ChartSegment[] = Object.entries(breakdown)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => ({
      key,
      label: key.replace(/_/g, " "),
      value: count,
      color: STATUS_COLORS[key] || "#94a3b8",
    }))
    .sort((a, b) => b.value - a.value);

  const total = segments.reduce((acc, s) => acc + s.value, 0);
  if (total === 0) {
    return (
      <div className="flex h-44 items-center justify-center text-xs text-slate-400">
        No shipment status records available yet.
      </div>
    );
  }

  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  let offsetAcc = 0;

  return (
    <div className="flex flex-col items-center gap-4 sm:flex-row">
      <div className="relative shrink-0">
        <svg
          viewBox="0 0 140 140"
          className="h-36 w-36"
          role="img"
          aria-label="Shipment status distribution donut chart"
        >
          <circle
            cx="70"
            cy="70"
            r={radius}
            fill="none"
            stroke="currentColor"
            strokeWidth="18"
            className="text-slate-100 dark:text-slate-800"
          />
          <g transform="rotate(-90 70 70)">
            {segments.map((seg) => {
              const frac = seg.value / total;
              const segLen = frac * circumference;
              const dashOffset = -offsetAcc;
              offsetAcc += segLen;
              const active = hoveredKey === seg.key;
              return (
                <circle
                  key={seg.key}
                  cx="70"
                  cy="70"
                  r={radius}
                  fill="none"
                  stroke={seg.color}
                  strokeWidth={active ? 22 : 18}
                  strokeDasharray={`${Math.max(segLen - 1.2, 0)} ${circumference}`}
                  strokeDashoffset={dashOffset}
                  className="cursor-pointer transition-all duration-150 motion-reduce:transition-none"
                  onMouseEnter={() => setHoveredKey(seg.key)}
                  onMouseLeave={() => setHoveredKey(null)}
                >
                  <title>{`${seg.label}: ${seg.value} (${Math.round(frac * 100)}%)`}</title>
                </circle>
              );
            })}
          </g>
          <text
            x="70"
            y="67"
            textAnchor="middle"
            className="fill-slate-900 text-lg font-semibold dark:fill-white"
          >
            {hoveredKey
              ? segments.find((s) => s.key === hoveredKey)?.value ?? total
              : total}
          </text>
          <text
            x="70"
            y="84"
            textAnchor="middle"
            className="fill-slate-500 text-[9px] uppercase tracking-wide dark:fill-slate-400"
          >
            {hoveredKey ? "selected" : "shipments"}
          </text>
        </svg>
      </div>

      <div className="w-full min-w-0 flex-1 space-y-1.5">
        {segments.map((seg) => {
          const pct = Math.round((seg.value / total) * 100);
          return (
            <button
              key={seg.key}
              type="button"
              onMouseEnter={() => setHoveredKey(seg.key)}
              onMouseLeave={() => setHoveredKey(null)}
              onFocus={() => setHoveredKey(seg.key)}
              onBlur={() => setHoveredKey(null)}
              className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left text-xs transition ${
                hoveredKey === seg.key
                  ? "bg-slate-100 dark:bg-slate-800"
                  : "hover:bg-slate-50 dark:hover:bg-slate-800/50"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2">
                <span
                  className="h-2.5 w-2.5 shrink-0 rounded-full"
                  style={{ backgroundColor: seg.color }}
                />
                <span className="truncate capitalize text-slate-700 dark:text-slate-200">
                  {seg.label}
                </span>
              </span>
              <span className="shrink-0 font-mono text-[11px] text-slate-500 dark:text-slate-400">
                {seg.value} ({pct}%)
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
};

export const HorizontalBarSvgChart: React.FC<{
  title: string;
  items: Array<{ key: string; label: string; count: number; color?: string }>;
  emptyText?: string;
}> = ({ title, items, emptyText = "No records available yet." }) => {
  const total = items.reduce((acc, i) => acc + i.count, 0);
  const maxVal = items.reduce((acc, i) => Math.max(acc, i.count), 0);

  if (total === 0) {
    return (
      <div className="flex h-36 items-center justify-center text-xs text-slate-400">
        {emptyText}
      </div>
    );
  }

  return (
    <div className="space-y-2.5" role="list" aria-label={title}>
      {items.map((item) => {
        const pctTotal = total > 0 ? Math.round((item.count / total) * 100) : 0;
        const pctWidth = item.count > 0 && maxVal > 0 ? Math.max((item.count / maxVal) * 100, 4) : 0;
        const fillColor = item.color || "#4f46e5";
        return (
          <div key={item.key} className="space-y-1 text-xs" role="listitem">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-medium text-slate-700 dark:text-slate-200">
                {item.label}
              </span>
              <span className="shrink-0 font-mono text-[11px] text-slate-500 dark:text-slate-400">
                {item.count} ({pctTotal}%)
              </span>
            </div>
            <svg viewBox="0 0 240 8" className="h-2 w-full overflow-visible" aria-hidden="true">
              <rect
                x="0"
                y="0"
                width="240"
                height="8"
                rx="4"
                className="fill-slate-100 dark:fill-slate-800"
              />
              <rect
                x="0"
                y="0"
                width={(240 * pctWidth) / 100}
                height="8"
                rx="4"
                fill={fillColor}
              >
                <title>{`${item.label}: ${item.count} (${pctTotal}%)`}</title>
              </rect>
            </svg>
          </div>
        );
      })}
    </div>
  );
};

export function buildLanguageAndReasonSeries(
  reasonBreakdown: Record<string, number>,
  languageBreakdown: Record<string, number>
): {
  reasonItems: Array<{ key: string; label: string; count: number; color: string }>;
  langItems: Array<{ key: string; label: string; count: number; color: string }>;
} {
  const reasonItems = Object.entries(reasonBreakdown)
    .filter(([, c]) => c > 0)
    .map(([key, count]) => ({
      key,
      label: formatReasonLabel(key),
      count,
      color: "#4f46e5",
    }))
    .sort((a, b) => b.count - a.count);

  const langItems = Object.entries(languageBreakdown)
    .filter(([, c]) => c > 0)
    .map(([key, count]) => ({
      key,
      label: formatLanguageLabel(key),
      count,
      color: LANG_COLORS[key] || "#0ea5e9",
    }))
    .sort((a, b) => b.count - a.count);

  return {
    reasonItems,
    langItems,
  };
};

export const ActivityTrendLineChart: React.FC<{
  points: Array<{ date: string; received: number; actioned: number; rto: number }>;
}> = ({ points }) => {
  if (!points || points.length === 0) {
    return (
      <div className="flex h-44 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-400 dark:border-slate-800">
        No persisted activity timestamps recorded yet.
      </div>
    );
  }

  const maxY = Math.max(
    1,
    ...points.map((p) => Math.max(p.received, p.actioned, p.rto))
  );
  const w = 440;
  const h = 140;
  const padX = 28;
  const padY = 16;
  const innerW = w - padX * 2;
  const innerH = h - padY * 2;

  const xFor = (idx: number) =>
    points.length === 1
      ? w / 2
      : padX + (idx / Math.max(points.length - 1, 1)) * innerW;
  const yFor = (val: number) => padY + innerH - (val / maxY) * innerH;

  const makePath = (vals: number[]) =>
    vals.map((v, i) => `${i === 0 ? "M" : "L"} ${xFor(i).toFixed(1)} ${yFor(v).toFixed(1)}`).join(" ");

  return (
    <div className="space-y-2">
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="h-40 w-full"
        role="img"
        aria-label="Persisted NDR and recovery action activity trend chart"
      >
        {[0, 0.5, 1].map((tick) => {
          const y = padY + innerH * (1 - tick);
          return (
            <g key={tick}>
              <line
                x1={padX}
                x2={w - padX}
                y1={y}
                y2={y}
                stroke="currentColor"
                strokeDasharray="3 3"
                className="text-slate-200 dark:text-slate-800"
              />
              <text
                x={padX - 6}
                y={y + 3}
                textAnchor="end"
                className="fill-slate-400 text-[9px]"
              >
                {Math.round(maxY * tick)}
              </text>
            </g>
          );
        })}

        {points.length > 1 && (
          <>
            <path
              d={makePath(points.map((p) => p.received))}
              fill="none"
              stroke="#6366f1"
              strokeWidth="2.2"
            />
            <path
              d={makePath(points.map((p) => p.actioned))}
              fill="none"
              stroke="#10b981"
              strokeWidth="2.2"
            />
          </>
        )}

        {points.map((p, i) => {
          const cx = xFor(i);
          return (
            <g key={p.date}>
              <circle cx={cx} cy={yFor(p.received)} r="4" fill="#6366f1">
                <title>{`${p.date}: ${p.received} received, ${p.actioned} actioned, ${p.rto} RTO`}</title>
              </circle>
              <circle cx={cx} cy={yFor(p.actioned)} r="3.5" fill="#10b981">
                <title>{`${p.date}: ${p.actioned} actioned`}</title>
              </circle>
              {(points.length <= 7 || i === 0 || i === points.length - 1 || i === Math.floor(points.length / 2)) && (
                <text
                  x={cx}
                  y={h - 2}
                  textAnchor="middle"
                  className="fill-slate-400 text-[9px]"
                >
                  {p.date.slice(5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400">
        <div className="flex items-center gap-4">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-indigo-500" /> Conversations Started
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" /> Confirmed Actions
          </span>
        </div>
        <span>{points.length} IST date bucket{points.length === 1 ? "" : "s"} (persisted timestamps)</span>
      </div>
    </div>
  );
};

export const DecisionSourceChart: React.FC<{
  metrics: OpsMetrics;
}> = ({ metrics }) => {
  const items = Object.entries(metrics.gate_breakdown).map(([key, count]) => ({
    key,
    label: SOURCE_BADGE[key]?.label || key.replace(/_/g, " "),
    count,
    color:
      key === "rule"
        ? "#10b981"
        : key === "approved_pattern"
        ? "#4f46e5"
        : key === "llm"
        ? "#f59e0b"
        : key === "human"
        ? "#0ea5e9"
        : "#64748b",
  }));

  const successfulReplies =
    metrics.successful_llm_replies_count ?? metrics.gate_breakdown.llm ?? 0;

  return (
    <div className="space-y-3">
      <HorizontalBarSvgChart title="AI Decision Source Distribution" items={items} />
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
        <strong>Gemini Calls vs Replies:</strong> {metrics.total_llm_calls} provider invocations ·{" "}
        {successfulReplies} final AI-sourced customer replies (low-confidence or clarified turns fall
        back to templates/rules).
      </div>
    </div>
  );
};
