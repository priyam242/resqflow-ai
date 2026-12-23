import React, { useState } from "react";
import {
  Activity,
  BarChart3,
  BookOpenCheck,
  ChevronLeft,
  ChevronRight,
  Cpu,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquare,
  Monitor,
  Moon,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  X,
} from "lucide-react";
import type { RuntimeStatusResponse } from "../../types";
import type { ThemePreference } from "../../hooks/useTheme";
import { BrandLockup } from "../ui/BrandLogo";

export type NavSection =
  | "overview"
  | "ops"
  | "intelligence"
  | "patterns"
  | "brands"
  | "eval"
  | "health";

export const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "ops", label: "Live Operations", icon: MessageSquare },
  { id: "intelligence", label: "AI Intelligence", icon: Cpu },
  { id: "patterns", label: "Knowledge Base", icon: BookOpenCheck },
  { id: "brands", label: "Brand Policies", icon: SlidersHorizontal },
  { id: "eval", label: "Evaluation Lab", icon: BarChart3 },
  { id: "health", label: "System Health", icon: Activity },
];

interface AppShellProps {
  activePage: NavSection;
  onSelectPage: (page: NavSection) => void;
  runtimeStatus: RuntimeStatusResponse | null;
  lastRefreshedAt: string | null;
  refreshing: boolean;
  onRefresh: () => void;
  onSignOut: () => void;
  themePreference: ThemePreference;
  onChangeTheme: (pref: ThemePreference) => void;
  scopeNotice: string;
  demoMode?: boolean;
  headerActions?: React.ReactNode;
  children: React.ReactNode;
}

export const AppShell: React.FC<AppShellProps> = ({
  activePage,
  onSelectPage,
  runtimeStatus,
  lastRefreshedAt,
  refreshing,
  onRefresh,
  onSignOut,
  themePreference,
  onChangeTheme,
  scopeNotice,
  demoMode = false,
  headerActions,
  children,
}) => {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const currentMeta = NAV_ITEMS.find((n) => n.id === activePage) || NAV_ITEMS[0];

  const handleNavClick = (id: NavSection) => {
    onSelectPage(id);
    setMobileOpen(false);
  };

  const SidebarBody = ({ isMobile = false }: { isMobile?: boolean }) => (
    <div className="flex h-full flex-col justify-between">
      <div>
        <div className="flex h-14 items-center justify-between border-b border-slate-200 px-3.5 dark:border-slate-800">
          <BrandLockup collapsed={collapsed && !isMobile} />
          {!isMobile ? (
            <button
              type="button"
              onClick={() => setCollapsed((prev) => !prev)}
              className="hidden rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200 lg:inline-flex"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              {collapsed ? (
                <ChevronRight className="h-4 w-4" />
              ) : (
                <ChevronLeft className="h-4 w-4" />
              )}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              aria-label="Close navigation menu"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        <nav className="space-y-1 p-2.5" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => handleNavClick(item.id)}
                title={collapsed && !isMobile ? item.label : undefined}
                aria-current={active ? "page" : undefined}
                className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${
                  active
                    ? "bg-slate-900 text-white shadow-sm dark:bg-indigo-600 dark:text-white dark:ring-1 dark:ring-indigo-400/50"
                    : "text-slate-700 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-200 dark:hover:bg-slate-800 dark:hover:text-white"
                } ${collapsed && !isMobile ? "justify-center px-2" : ""}`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {(!collapsed || isMobile) && <span className="truncate">{item.label}</span>}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="space-y-2.5 border-t border-slate-200 p-3 dark:border-slate-800">
        {(!collapsed || isMobile) && (
          <div className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800/85">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-800 dark:text-white">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
              <span className="truncate">
                {demoMode ? "Sandbox Demo Mode" : "Operator Access"}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
              {demoMode
                ? "Isolated synthetic showcase. Zero production DB or live TMS calls."
                : scopeNotice}
            </p>
          </div>
        )}

        <div
          className={`flex items-center rounded-lg border border-slate-200 bg-slate-50 p-0.5 dark:border-slate-700 dark:bg-slate-800/85 ${
            collapsed && !isMobile ? "flex-col gap-0.5" : "justify-between"
          }`}
          role="group"
          aria-label="Theme switcher"
        >
          {(
            [
              ["light", Sun, "Light"],
              ["dark", Moon, "Dark"],
              ["system", Monitor, "Auto"],
            ] as const
          ).map(([pref, Icon, lbl]) => {
            const active = themePreference === pref;
            return (
              <button
                key={pref}
                type="button"
                onClick={() => onChangeTheme(pref)}
                title={`Theme: ${lbl}`}
                aria-label={`Set ${lbl} theme`}
                aria-pressed={active}
                className={`flex flex-1 items-center justify-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
                  active
                    ? "bg-white text-slate-900 shadow-sm dark:bg-slate-700 dark:text-white"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                }`}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" />
                {(!collapsed || isMobile) && <span>{lbl}</span>}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={onSignOut}
          title={demoMode ? "Exit Demo" : "Sign Out"}
          className={`flex w-full items-center gap-2 rounded-lg border border-slate-200 px-2.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800 ${
            collapsed && !isMobile ? "justify-center px-2" : ""
          }`}
        >
          <LogOut className="h-3.5 w-3.5 shrink-0" />
          {(!collapsed || isMobile) && <span>{demoMode ? "Exit Demo" : "Sign Out"}</span>}
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen w-full overflow-x-hidden bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-slate-100">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 border-r border-slate-200 bg-white transition-all duration-150 dark:border-slate-800 dark:bg-[#0F172A] lg:block ${
          collapsed ? "w-[68px]" : "w-60"
        }`}
      >
        <div className="sticky top-0 h-screen">
          <SidebarBody />
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 h-full w-64 border-r border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-900">
            <SidebarBody isMobile />
          </aside>
        </div>
      )}

      {/* Main Content Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 px-3 py-2.5 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 sm:px-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2.5">
              <button
                type="button"
                onClick={() => setMobileOpen(true)}
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800 lg:hidden"
                aria-label="Open navigation menu"
              >
                <Menu className="h-4 w-4" />
              </button>
              <div className="min-w-0">
                <h1 className="truncate text-sm font-semibold text-slate-900 dark:text-white sm:text-base">
                  {currentMeta.label}
                </h1>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                  <span className="inline-flex items-center gap-1">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        demoMode
                          ? "bg-amber-500"
                          : runtimeStatus
                          ? "bg-emerald-500"
                          : "bg-amber-500"
                      }`}
                    />
                    {demoMode
                      ? "Isolated Demo Mode · Synthetic Browser Data (No Live Writes)"
                      : runtimeStatus
                      ? `API Connected · ${runtimeStatus.database_dialect}`
                      : "Connecting..."}
                  </span>
                  {lastRefreshedAt && (
                    <span className="hidden sm:inline">· Updated {lastRefreshedAt}</span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {headerActions}
              <button
                type="button"
                onClick={onRefresh}
                disabled={refreshing}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
                <span className="hidden sm:inline">Refresh</span>
              </button>
            </div>
          </div>
        </header>

        <main className="min-w-0 flex-1 p-3 sm:p-5">{children}</main>
      </div>
    </div>
  );
};
