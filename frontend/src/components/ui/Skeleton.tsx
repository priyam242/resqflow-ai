import React from "react";

export const SkeletonBlock: React.FC<{ className?: string }> = ({ className = "h-4 w-full" }) => (
  <div
    className={`animate-pulse rounded-md bg-slate-200/75 dark:bg-slate-800 ${className}`}
    aria-hidden="true"
  />
);

export const DashboardSkeleton: React.FC = () => (
  <div className="space-y-4">
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
      {Array.from({ length: 6 }).map((_, i) => (
        <div
          key={i}
          className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
        >
          <SkeletonBlock className="h-3.5 w-24" />
          <SkeletonBlock className="mt-3 h-7 w-16" />
          <SkeletonBlock className="mt-2 h-3 w-32" />
        </div>
      ))}
    </div>
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <div className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <SkeletonBlock className="h-4 w-40" />
        <SkeletonBlock className="mt-4 h-36 w-full" />
      </div>
      <div className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <SkeletonBlock className="h-4 w-40" />
        <SkeletonBlock className="mt-4 h-36 w-full" />
      </div>
    </div>
  </div>
);
