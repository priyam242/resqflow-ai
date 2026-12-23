import React from "react";

interface BrandMarkProps {
  size?: number;
  className?: string;
}

export const BrandMark: React.FC<BrandMarkProps> = ({ size = 32, className = "" }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 32 32"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={className}
    aria-hidden="true"
  >
    <rect width="32" height="32" rx="8" fill="#0F172A" />
    <path
      d="M8 21C8 14.5 13 10 19.5 10H23"
      stroke="#6366F1"
      strokeWidth="2.4"
      strokeLinecap="round"
    />
    <path
      d="M20 6.5L23.5 10L20 13.5"
      stroke="#6366F1"
      strokeWidth="2.4"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <path
      d="M10.5 21.5L14 24.5L22.5 16"
      stroke="#10B981"
      strokeWidth="2.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <circle cx="8" cy="21" r="2.2" fill="#FFFFFF" />
  </svg>
);

interface BrandLockupProps {
  collapsed?: boolean;
  subtitle?: string;
  inverted?: boolean;
}

export const BrandLockup: React.FC<BrandLockupProps> = ({
  collapsed = false,
  subtitle = "AI Delivery Recovery",
  inverted = false,
}) => (
  <div className="flex items-center gap-2.5 min-w-0">
    <BrandMark size={32} className="shrink-0 ring-1 ring-slate-700/40 rounded-lg" />
    {!collapsed && (
      <div className="min-w-0 leading-tight">
        <div
          className={`truncate text-sm font-semibold tracking-tight ${
            inverted ? "text-white" : "text-slate-900 dark:text-white"
          }`}
        >
          ResQFlow
        </div>
        <div
          className={`truncate text-[11px] font-medium ${
            inverted ? "text-slate-400" : "text-slate-500 dark:text-slate-400"
          }`}
        >
          {subtitle}
        </div>
      </div>
    )}
  </div>
);
