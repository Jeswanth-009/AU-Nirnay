import React from "react";
import { Compass, FileSearch, ShieldCheck, Sparkles, X } from "lucide-react";

interface JudgeTourBarProps {
  visible: boolean;
  appMode: string;
  isDark: boolean;
  onDismiss: () => void;
  onStepPdfLineage: () => void;
  onStepCopilot: () => void;
  onStepGovernance: () => void;
}

export const JudgeTourBar: React.FC<JudgeTourBarProps> = ({
  visible,
  appMode,
  isDark,
  onDismiss,
  onStepPdfLineage,
  onStepCopilot,
  onStepGovernance,
}) => {
  if (!visible) return null;

  return (
    <div
      className={`px-4 py-2 border-b flex flex-wrap items-center justify-between gap-2 text-xs ${
        isDark
          ? "bg-amber-950/35 border-amber-500/30 text-amber-100"
          : "bg-amber-50 border-amber-200 text-slate-800"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 font-bold text-[#6B1D57] dark:text-amber-300">
          <Compass className="w-3.5 h-3.5" />
          90-Second Guided Judge Tour{appMode === "SANDBOX" ? " (Public Sandbox)" : ""}:
        </span>
        <button
          onClick={onStepPdfLineage}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-[#6B1D57] hover:bg-[#581647] text-white font-semibold transition-colors"
        >
          <FileSearch className="w-3 h-3" /> 1. Verify Cash Flow &amp; PDF BBox
        </button>
        <button
          onClick={onStepCopilot}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-[#D97706] hover:bg-amber-600 text-white font-semibold transition-colors"
        >
          <Sparkles className="w-3 h-3" /> 2. Ask RHP (Zero Auto-Decisions)
        </button>
        <button
          onClick={onStepGovernance}
          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md border font-semibold transition-colors ${
            isDark
              ? "bg-slate-900 border-slate-700 hover:bg-slate-800 text-slate-100"
              : "bg-white border-slate-300 hover:bg-slate-100 text-slate-800"
          }`}
        >
          <ShieldCheck className="w-3 h-3 text-emerald-500" /> 3. Test RBI 2025 CME &amp; 4-Eyes Lock
        </button>
      </div>
      <button
        onClick={onDismiss}
        title="Dismiss guided tour bar"
        className="p-1 rounded hover:bg-black/10 opacity-70 hover:opacity-100"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
};
