import React, { useEffect, useState } from "react";
import { Filter, Inbox, Search, X } from "lucide-react";
import type { ConversationSummary } from "../../types";
import {
  formatLanguageLabel,
  formatReasonLabel,
  formatRelativeTime,
  getStatusMeta,
} from "../../utils/labels";
import { Badge } from "../ui/Badge";

interface ShipmentQueueProps {
  conversations: ConversationSummary[];
  selectedId: string | null;
  search: string;
  statusFilter: string;
  reasonFilter: string;
  langFilter: string;
  modeFilter: string;
  onSearchChange: (v: string) => void;
  onStatusChange: (v: string) => void;
  onReasonChange: (v: string) => void;
  onLangChange: (v: string) => void;
  onModeChange: (v: string) => void;
  onSelect: (id: string) => void;
  onClearSelection: () => void;
}

export const ShipmentQueue: React.FC<ShipmentQueueProps> = ({
  conversations,
  selectedId,
  search,
  statusFilter,
  reasonFilter,
  langFilter,
  modeFilter,
  onSearchChange,
  onStatusChange,
  onReasonChange,
  onLangChange,
  onModeChange,
  onSelect,
  onClearSelection,
}) => {
  const [visibleLimit, setVisibleLimit] = useState(60);
  const hasFilters = Boolean(search || statusFilter || reasonFilter || langFilter || modeFilter);

  useEffect(() => {
    setVisibleLimit(60);
  }, [search, statusFilter, reasonFilter, langFilter, modeFilter]);

  const displayedConversations = conversations.slice(0, visibleLimit);
  const remainingCount = Math.max(conversations.length - displayedConversations.length, 0);

  const resetFilters = () => {
    onSearchChange("");
    onStatusChange("");
    onReasonChange("");
    onLangChange("");
    onModeChange("");
  };

  return (
    <section
      aria-label="Shipment queue"
      className="flex h-full min-h-0 flex-col rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="shrink-0 space-y-2 border-b border-slate-200 p-3 dark:border-slate-800">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900 dark:text-white">
            <Filter className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
            <span>Shipment Queue ({conversations.length})</span>
          </div>
          {selectedId && (
            <button
              type="button"
              onClick={onClearSelection}
              className="text-[11px] font-medium text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
            >
              Clear selection
            </button>
          )}
        </div>

        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search AWB, city, pincode..."
            aria-label="Search shipments"
            className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-7 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-white"
          />
          {search && (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="Clear search"
              className="absolute right-2 top-1.5 text-slate-400 hover:text-slate-600"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
          <select
            value={statusFilter}
            onChange={(e) => onStatusChange(e.target.value)}
            aria-label="Filter by status"
            className="min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs text-slate-700 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <option value="">All Statuses</option>
            <option value="awaiting_reply">Awaiting Reply</option>
            <option value="awaiting_confirmation">Awaiting Confirmation</option>
            <option value="awaiting_pincode">Awaiting Pincode</option>
            <option value="resolved">Resolved</option>
            <option value="escalated_no_reply">Awaiting late reply</option>
            <option value="opted_out">Opted Out</option>
          </select>

          <select
            value={reasonFilter}
            onChange={(e) => onReasonChange(e.target.value)}
            aria-label="Filter by failure reason"
            className="min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs text-slate-700 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <option value="">All Reasons</option>
            <option value="CUSTOMER_NOT_REACHABLE">Customer Unreachable</option>
            <option value="ADDRESS_ISSUE">Address Incomplete</option>
            <option value="COD_NOT_READY">COD Not Ready</option>
            <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery Request</option>
            <option value="CUSTOMER_REFUSED">Customer Refused</option>
          </select>

          <select
            value={langFilter}
            onChange={(e) => onLangChange(e.target.value)}
            aria-label="Filter by language"
            className="min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs text-slate-700 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <option value="">All Languages</option>
            <option value="en">English</option>
            <option value="hi">Hindi</option>
            <option value="hinglish">Hinglish</option>
            <option value="ta">Tamil</option>
          </select>

          <select
            value={modeFilter}
            onChange={(e) => onModeChange(e.target.value)}
            aria-label="Filter by handler mode"
            className="min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs text-slate-700 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <option value="">All Handlers</option>
            <option value="ai">AI Handling</option>
            <option value="human">Human Ops</option>
          </select>
        </div>

        {hasFilters && (
          <button
            type="button"
            onClick={resetFilters}
            className="text-[11px] font-medium text-indigo-600 hover:underline dark:text-indigo-400"
          >
            Reset all filters
          </button>
        )}
      </div>

      <div className="rq-scroll flex-1 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800/80">
        {conversations.length === 0 ? (
          <div className="flex flex-col items-center justify-center p-6 text-center">
            <Inbox className="h-8 w-8 text-slate-300 dark:text-slate-600" />
            <p className="mt-2 text-xs font-medium text-slate-700 dark:text-slate-300">
              No shipments match the current queue view
            </p>
            <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
              {hasFilters
                ? "Try clearing active filters above."
                : "Ingest NDRs from Sandbox Demo Tools or await TMS polling."}
            </p>
          </div>
        ) : (
          displayedConversations.map((item) => {
            const active = item.id === selectedId;
            const statusMeta = getStatusMeta(item.state === "resolved" ? item.resolved_outcome || item.state : item.state);
            const rel = formatRelativeTime(item.updated_at);
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? "true" : undefined}
                onClick={() => onSelect(item.id)}
                className={`w-full border-l-[3px] p-3 text-left transition ${
                  active
                    ? "border-l-indigo-600 bg-indigo-50/80 dark:border-l-indigo-400 dark:bg-indigo-950/40"
                    : "border-l-transparent hover:bg-slate-50 dark:hover:bg-slate-800/40"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="truncate font-mono text-xs font-semibold text-slate-900 dark:text-white">
                    {item.awb}
                  </span>
                  <Badge tone={statusMeta.tone} className="shrink-0">
                    {statusMeta.label}
                  </Badge>
                </div>

                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  <span>{formatReasonLabel(item.reason_code)}</span>
                  <span>·</span>
                  <span>{formatLanguageLabel(item.language)}</span>
                  {item.assigned_mode === "human" && !["escalated_no_reply", "human_active", "resolved"].includes(item.state) && (
                    <>
                      <span>·</span>
                      <span className="text-indigo-600 dark:text-indigo-400">Human Ops</span>
                    </>
                  )}
                </div>

                <p className="mt-1.5 line-clamp-2 text-xs leading-4 text-slate-700 dark:text-slate-200">
                  {item.last_message_preview || "Initial outreach pending..."}
                </p>

                <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                  <span>{item.customer_phone_masked}</span>
                  <span>{rel}</span>
                </div>
              </button>
            );
          })
        )}
        {remainingCount > 0 && (
          <div className="p-3 text-center">
            <button
              type="button"
              onClick={() => setVisibleLimit((prev) => prev + 60)}
              className="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              Show next {Math.min(remainingCount, 60)} shipments ({remainingCount} more)
            </button>
          </div>
        )}
      </div>
    </section>
  );
};
