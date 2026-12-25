import React, { useState } from "react";
import { X } from "lucide-react";
import type {
  ConversationDetail,
  ConversationSummary,
  VoiceCallResult,
} from "../types";
import { ChatThread } from "../components/chat/ChatThread";
import { SandboxDrawer } from "../components/operations/SandboxDrawer";
import { ShipmentQueue } from "../components/operations/ShipmentQueue";
import { ShipmentIntelligence } from "../components/shipments/ShipmentIntelligence";

interface LiveOperationsPageProps {
  conversations: ConversationSummary[];
  selectedId: string | null;
  detail: ConversationDetail | null;
  busy: boolean;
  search: string;
  statusFilter: string;
  reasonFilter: string;
  langFilter: string;
  modeFilter: string;
  customerInput: string;
  opsInput: string;
  opsAction: string;
  opsReattemptDate: string;
  opsReattemptSlot: "morning" | "afternoon" | "evening";
  opsAddrLine1: string;
  opsAddrLandmark: string;
  opsAddrCity: string;
  opsAddrPincode: string;
  opsConfirmPending: boolean;
  voicePreview: VoiceCallResult | null;
  onSearchChange: (v: string) => void;
  onStatusChange: (v: string) => void;
  onReasonChange: (v: string) => void;
  onLangChange: (v: string) => void;
  onModeChange: (v: string) => void;
  onSelectConversation: (id: string) => void;
  onClearSelection: () => void;
  onBootstrapSandbox: () => void;
  onCustomerInputChange: (v: string) => void;
  onSendSimulatedCustomerReply: (presetText?: string) => void;
  onOpsInputChange: (v: string) => void;
  onOpsActionChange: (v: string) => void;
  onOpsReattemptDateChange: (v: string) => void;
  onOpsReattemptSlotChange: (v: "morning" | "afternoon" | "evening") => void;
  onOpsAddrLine1Change: (v: string) => void;
  onOpsAddrLandmarkChange: (v: string) => void;
  onOpsAddrCityChange: (v: string) => void;
  onOpsAddrPincodeChange: (v: string) => void;
  onCancelOpsConfirm: () => void;
  onSendOpsMessage: (confirmed?: boolean) => void;
  onTakeoverToggle: () => void;
  onSimulateVoiceCall: () => void;
}

export const LiveOperationsPage: React.FC<LiveOperationsPageProps> = ({
  conversations,
  selectedId,
  detail,
  busy,
  search,
  statusFilter,
  reasonFilter,
  langFilter,
  modeFilter,
  customerInput,
  opsInput,
  opsAction,
  opsReattemptDate,
  opsReattemptSlot,
  opsAddrLine1,
  opsAddrLandmark,
  opsAddrCity,
  opsAddrPincode,
  opsConfirmPending,
  voicePreview,
  onSearchChange,
  onStatusChange,
  onReasonChange,
  onLangChange,
  onModeChange,
  onSelectConversation,
  onClearSelection,
  onBootstrapSandbox,
  onCustomerInputChange,
  onSendSimulatedCustomerReply,
  onOpsInputChange,
  onOpsActionChange,
  onOpsReattemptDateChange,
  onOpsReattemptSlotChange,
  onOpsAddrLine1Change,
  onOpsAddrLandmarkChange,
  onOpsAddrCityChange,
  onOpsAddrPincodeChange,
  onCancelOpsConfirm,
  onSendOpsMessage,
  onTakeoverToggle,
  onSimulateVoiceCall,
}) => {
  const [mobilePane, setMobilePane] = useState<"queue" | "chat">("queue");
  const [mobileDetailsOpen, setMobileDetailsOpen] = useState(false);

  const handleSelect = (id: string) => {
    onSelectConversation(id);
    setMobilePane("chat");
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 sm:gap-2.5">
      <div className="shrink-0">
        <SandboxDrawer
          hasSelectedConversation={Boolean(selectedId)}
          busy={busy}
          onBootstrapSandbox={onBootstrapSandbox}
          onSendSimulatedCustomerReply={(t) => {
            setMobilePane("chat");
            onSendSimulatedCustomerReply(t);
          }}
        />
      </div>

      {/* Mobile Queue/Chat Switcher */}
      <div className="flex shrink-0 rounded-lg border border-slate-200 bg-white p-1 dark:border-slate-800 dark:bg-slate-900 lg:hidden">
        <button
          type="button"
          onClick={() => setMobilePane("queue")}
          className={`flex-1 rounded-md py-1.5 text-xs font-medium transition ${
            mobilePane === "queue"
              ? "bg-slate-900 text-white dark:bg-indigo-600"
              : "text-slate-600 dark:text-slate-300"
          }`}
        >
          Queue ({conversations.length})
        </button>
        <button
          type="button"
          onClick={() => setMobilePane("chat")}
          className={`flex-1 rounded-md py-1.5 text-xs font-medium transition ${
            mobilePane === "chat"
              ? "bg-slate-900 text-white dark:bg-indigo-600"
              : "text-slate-600 dark:text-slate-300"
          }`}
        >
          Conversation {detail ? `(${detail.conversation.awb})` : ""}
        </button>
      </div>

      {/* Desktop 3-Panel & Mobile Active-Tab Bounded Flex Workspace */}
      <div className="flex min-h-0 flex-1 flex-col lg:grid lg:grid-cols-12 lg:gap-3">
        <div
          className={`${
            mobilePane === "queue" ? "flex min-h-0 flex-1 flex-col" : "hidden"
          } lg:col-span-4 lg:block lg:h-full lg:min-h-0 xl:col-span-3`}
        >
          <ShipmentQueue
            conversations={conversations}
            selectedId={detail?.conversation.id ?? selectedId}
            search={search}
            statusFilter={statusFilter}
            reasonFilter={reasonFilter}
            langFilter={langFilter}
            modeFilter={modeFilter}
            onSearchChange={onSearchChange}
            onStatusChange={onStatusChange}
            onReasonChange={onReasonChange}
            onLangChange={onLangChange}
            onModeChange={onModeChange}
            onSelect={handleSelect}
            onClearSelection={onClearSelection}
          />
        </div>

        <div
          className={`${
            mobilePane === "chat" ? "flex min-h-0 flex-1 flex-col" : "hidden"
          } lg:col-span-8 lg:block lg:h-full lg:min-h-0 xl:col-span-6`}
        >
          <ChatThread
            detail={detail}
            busy={busy}
            customerInput={customerInput}
            opsInput={opsInput}
            opsAction={opsAction}
            opsReattemptDate={opsReattemptDate}
            opsReattemptSlot={opsReattemptSlot}
            opsAddrLine1={opsAddrLine1}
            opsAddrLandmark={opsAddrLandmark}
            opsAddrCity={opsAddrCity}
            opsAddrPincode={opsAddrPincode}
            opsConfirmPending={opsConfirmPending}
            voicePreview={voicePreview}
            onCustomerInputChange={onCustomerInputChange}
            onSendSimulatedCustomerReply={() => onSendSimulatedCustomerReply()}
            onOpsInputChange={onOpsInputChange}
            onOpsActionChange={onOpsActionChange}
            onOpsReattemptDateChange={onOpsReattemptDateChange}
            onOpsReattemptSlotChange={onOpsReattemptSlotChange}
            onOpsAddrLine1Change={onOpsAddrLine1Change}
            onOpsAddrLandmarkChange={onOpsAddrLandmarkChange}
            onOpsAddrCityChange={onOpsAddrCityChange}
            onOpsAddrPincodeChange={onOpsAddrPincodeChange}
            onCancelOpsConfirm={onCancelOpsConfirm}
            onSendOpsMessage={onSendOpsMessage}
            onTakeoverToggle={onTakeoverToggle}
            onSimulateVoiceCall={onSimulateVoiceCall}
            onOpenMobileDetails={() => setMobileDetailsOpen(true)}
          />
        </div>

        <div className="hidden xl:col-span-3 xl:block xl:h-full xl:min-h-0">
          <ShipmentIntelligence detail={detail} />
        </div>
      </div>

      {/* Tablet / Mobile Shipment Intelligence Drawer */}
      {mobileDetailsOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end xl:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Shipment intelligence drawer"
        >
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            onClick={() => setMobileDetailsOpen(false)}
          />
          <div className="relative z-10 flex h-full w-full max-w-sm flex-col bg-[#F8FAFC] shadow-xl dark:bg-slate-950">
            <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
              <span className="text-xs font-semibold text-slate-900 dark:text-white">
                Shipment Intelligence
              </span>
              <button
                type="button"
                onClick={() => setMobileDetailsOpen(false)}
                aria-label="Close shipment details"
                className="rounded-md p-1 text-slate-500 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-3">
              <ShipmentIntelligence detail={detail} />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
