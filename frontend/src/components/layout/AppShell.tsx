import React, { useState } from "react";
import {
  Activity,
  BarChart3,
  BookOpenCheck,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Info,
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
  lockViewportHeight?: boolean;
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
  lockViewportHeight = false,
  headerActions,
  children,
}) => {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [scopeDetailsOpen, setScopeDetailsOpen] = useState(false);
  const currentMeta = NAV_ITEMS.find((n) => n.id === activePage) || NAV_ITEMS[0];

  const handleNavClick = (id: NavSection) => {
    onSelectPage(id);
    setMobileOpen(false);
  };

  const SidebarBody = ({ isMobile = false }: { isMobile?: boolean }) => (
    <div className="flex h-full min-h-0 flex-col">
      {/* Top: Brand Lockup & Collapse Toggle */}
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-slate-200 px-3.5 dark:border-slate-800">
        <BrandLockup collapsed={collapsed && !isMobile} />
        {!isMobile ? (
          <button
            type="button"
            onClick={() => setCollapsed((prev) => !prev)}
            className="hidden rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:hover:bg-slate-800 dark:hover:text-slate-200 lg:inline-flex"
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

      {/* Middle: Primary Navigation (scrolls independently only when screen is short) */}
      <nav
        className="rq-scroll min-h-0 flex-1 space-y-1 overflow-y-auto p-2.5"
        aria-label="Primary navigation"
      >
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

      {/* Bottom: Compact Account Strip, Segmented Theme Switcher, and Sign Out */}
      <div
        data-testid="sidebar-footer"
        className="shrink-0 space-y-2 border-t border-slate-200 bg-white/95 p-2.5 dark:border-slate-800 dark:bg-[#0F172A]/95"
      >
        {!collapsed || isMobile ? (
          <div className="rounded-lg border border-slate-200/90 bg-slate-50/90 px-2.5 py-1.5 dark:border-slate-800 dark:bg-slate-800/60">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-400">
                  <ShieldCheck className="h-3.5 w-3.5" />
                </span>
                <div className="min-w-0">
                  <div className="truncate text-[11px] font-semibold leading-tight text-slate-900 dark:text-white">
                    {demoMode ? "Sandbox Demo" : "Operator Access"}
                  </div>
                  <div className="truncate text-[10px] leading-tight text-slate-500 dark:text-slate-400">
                    {demoMode ? "Isolated Synthetic Mode" : "Global Admin Console"}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setScopeDetailsOpen((prev) => !prev)}
                aria-expanded={scopeDetailsOpen}
                aria-label="Show access scope details"
                title={scopeNotice}
                className="shrink-0 rounded-md p-1 text-slate-400 hover:bg-slate-200/70 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:hover:bg-slate-700 dark:hover:text-slate-200"
              >
                <Info className="h-3.5 w-3.5" />
              </button>
            </div>
            {scopeDetailsOpen && (
              <p className="mt-1.5 border-t border-slate-200/80 pt-1.5 text-[10px] leading-4 text-slate-600 dark:border-slate-700 dark:text-slate-300">
                {scopeNotice}
              </p>
            )}
          </div>
        ) : (
          <div
            title={`${demoMode ? "Sandbox Demo" : "Global Admin Console"}: ${scopeNotice}`}
            className="flex items-center justify-center rounded-lg border border-slate-200/80 bg-slate-50 py-1.5 text-emerald-600 dark:border-slate-800 dark:bg-slate-800/60 dark:text-emerald-400"
          >
            <ShieldCheck className="h-4 w-4" />
          </div>
        )}

        <div
          className={`rounded-lg border border-slate-200 bg-slate-50 p-0.5 dark:border-slate-700 dark:bg-slate-800/85 ${
            collapsed && !isMobile ? "flex flex-col gap-0.5" : "grid grid-cols-3 gap-0.5"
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
                className={`flex h-7 items-center justify-center gap-1 rounded-md px-1.5 text-[11px] font-medium transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${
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
          data-testid="sidebar-signout-btn"
          title={demoMode ? "Exit Demo" : "Sign Out"}
          aria-label={demoMode ? "Exit Demo" : "Sign Out"}
          className={`flex min-h-[42px] w-full items-center gap-2 rounded-lg border border-red-200/80 bg-red-50/40 px-3 py-2 text-xs font-semibold text-red-700 transition hover:border-red-300 hover:bg-red-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500 dark:border-red-900/50 dark:bg-red-950/20 dark:text-red-300 dark:hover:border-red-800/80 dark:hover:bg-red-950/45 ${
            collapsed && !isMobile ? "justify-center px-2" : "justify-center"
          }`}
        >
          <LogOut className="h-4 w-4 shrink-0" />
          {(!collapsed || isMobile) && <span>{demoMode ? "Exit Demo" : "Sign Out"}</span>}
        </button>
      </div>
    </div>
  );

  return (
    <div
      className={`flex w-full overflow-x-clip bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-slate-100 ${
        lockViewportHeight ? "h-dvh overflow-hidden" : "min-h-dvh lg:h-dvh lg:overflow-hidden"
      }`}
    >
      {/* Desktop Sidebar (viewport-height anchored across every route) */}
      <aside
        data-testid="desktop-sidebar"
        className={`hidden shrink-0 border-r border-slate-200 bg-white transition-all duration-150 dark:border-slate-800 dark:bg-[#0F172A] lg:flex lg:h-full lg:flex-col ${
          collapsed ? "w-[68px]" : "w-60"
        }`}
      >
        <SidebarBody />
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
      <div
        className={`flex min-w-0 flex-1 flex-col ${
          lockViewportHeight ? "h-full min-h-0" : "lg:h-full lg:min-h-0"
        }`}
      >
        <header className="sticky top-0 z-30 shrink-0 border-b border-slate-200 bg-white/95 px-3 py-2.5 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 sm:px-5">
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

        <main
          data-testid="main-scroll-container"
          className={
            lockViewportHeight
              ? "flex min-h-0 flex-1 flex-col overflow-hidden p-2.5 sm:p-4"
              : "rq-scroll min-w-0 flex-1 overflow-y-auto p-3 sm:p-5 lg:min-h-0"
          }
        >
          {children}
        </main>
      </div>
    </div>
  );
};
