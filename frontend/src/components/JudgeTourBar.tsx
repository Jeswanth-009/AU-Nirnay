import React from "react";
import { Compass, FileSearch, ShieldCheck, Sparkles, X } from "lucide-react";

interface JudgeTourBarProps {
  visible: boolean;
  appMode: string;
  onDismiss: () => void;
  onStepPdfLineage: () => void;
  onStepCopilot: () => void;
  onStepGovernance: () => void;
}

export const JudgeTourBar: React.FC<JudgeTourBarProps> = ({
  visible,
  appMode,
  onDismiss,
  onStepPdfLineage,
  onStepCopilot,
  onStepGovernance,
}) => {
  if (!visible) return null;

  return (
    <div className="px-4 py-2 border-b border-[#EC691F]/25 bg-gradient-to-r from-[#241436] via-[#1B122C] to-[#261614] flex flex-wrap items-center justify-between gap-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 font-bold text-[#FDBA8C]">
          <Compass className="w-3.5 h-3.5 text-[#EC691F]" />
          90s Guided Judge Tour{appMode === "SANDBOX" ? " · Public Sandbox" : ""}:
        </span>
        <button
          onClick={onStepPdfLineage}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#EC691F] hover:bg-[#F97B35] text-white font-semibold transition-colors shadow-sm"
        >
          <FileSearch className="w-3 h-3" /> 1. Cash Divergence &amp; PDF BBox
        </button>
        <button
          onClick={onStepCopilot}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#42265E] hover:bg-[#57327A] border border-purple-400/30 text-white font-semibold transition-colors"
        >
          <Sparkles className="w-3 h-3 text-[#FDBA8C]" /> 2. Ask RHP (Zero Auto-Decisions)
        </button>
        <button
          onClick={onStepGovernance}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#161126] hover:bg-[#231B3B] border border-purple-400/25 text-[#E8E2FA] font-semibold transition-colors"
        >
          <ShieldCheck className="w-3 h-3 text-emerald-400" /> 3. RBI 2025 CME &amp; 4-Eyes Lock
        </button>
      </div>
      <button
        onClick={onDismiss}
        title="Dismiss tour bar"
        className="p-1 rounded-lg hover:bg-white/10 text-[#9D94B8] hover:text-white"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
};
