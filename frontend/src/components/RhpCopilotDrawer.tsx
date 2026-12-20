import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ExternalLink,
  Send,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import {
  askCopilot,
  type ActorRole,
  type CopilotCitation,
  type CopilotResponse,
} from "../api";

interface RhpCopilotDrawerProps {
  open: boolean;
  dealId: string;
  issuerName: string;
  actorRole: ActorRole;
  appMode?: string;
  isDark?: boolean;
  onClose: () => void;
  onJumpToCitation: (cit: CopilotCitation) => void;
}

const SUGGESTED_PROMPTS = [
  "Why was FY26 operating cash flow negative despite positive PAT?",
  "What changed between the DRHP and RHP filings?",
  "Summarize material litigation and tax proceedings.",
  "Should AU Bank bid in this IPO?",
];

export const RhpCopilotDrawer: React.FC<RhpCopilotDrawerProps> = ({
  open,
  dealId,
  issuerName,
  actorRole,
  appMode = "LOCAL",
  onClose,
  onJumpToCitation,
}) => {
  const isSandbox = appMode === "SANDBOX";
  const [question, setQuestion] = useState("");
  const [useLlm, setUseLlm] = useState(!isSandbox);
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState<CopilotResponse[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setUseLlm(appMode !== "SANDBOX");
  }, [appMode]);

  if (!open) return null;

  const submitQuestion = async (qText: string) => {
    const clean = qText.trim();
    if (!clean || loading) return;
    setLoading(true);
    setError(null);
    setQuestion("");
    try {
      const resp = await askCopilot(dealId, clean, useLlm, actorRole);
      setHistory((prev) => [resp, ...prev]);
    } catch (e: any) {
      setError(e.message || "Copilot request failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-xs">
      <div className="flex-1" onClick={onClose} />
      <aside className="w-full max-w-xl h-full border-l border-white/10 bg-[#0D0D13] text-[#F4F4F7] shadow-[0_0_80px_rgba(0,0,0,0.85)] flex flex-col">
        {/* Drawer Header */}
        <div className="px-5 py-3.5 border-b border-white/10 bg-[#12121A] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-[#EC691F] to-[#42265E] text-white flex items-center justify-center shadow-md">
              <Sparkles className="w-4 h-4" />
            </div>
            <div>
              <div className="text-sm font-bold text-white leading-tight">Ask the RHP — Citation Copilot</div>
              <div className="text-[11px] font-mono text-zinc-400">
                {issuerName} · Claim-Verified · Zero Auto-Decisions
              </div>
            </div>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-white/10 text-zinc-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Suggested Prompts Strip */}
        <div className="px-5 py-3 border-b border-white/10 bg-[#111118] space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
              Banker Diligence Prompts
            </span>
            <label className="flex items-center gap-1.5 text-[11px] font-mono text-zinc-400">
              <input
                type="checkbox"
                disabled={isSandbox}
                checked={useLlm}
                onChange={(e) => setUseLlm(e.target.checked)}
              />
              {isSandbox ? "Extractive Mode (Cloud Sandbox)" : "Local Qwen2.5-7B"}
            </label>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {SUGGESTED_PROMPTS.map((p) => (
              <button
                key={p}
                disabled={loading}
                onClick={() => void submitQuestion(p)}
                className="text-left text-[11px] px-2.5 py-1 rounded-lg bg-[#181822] hover:bg-[#222230] border border-white/10 hover:border-[#EC691F]/50 text-zinc-200 transition-colors disabled:opacity-40"
              >
                {p}
              </button>
            ))}
          </div>
        </div>

        {/* Conversation Stream */}
        <div className="flex-1 overflow-auto p-5 space-y-4">
          {error && (
            <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs font-mono text-rose-300">
              {error}
            </div>
          )}

          {loading && (
            <div className="p-4 rounded-2xl border border-[#EC691F]/35 bg-[#15151E] text-xs font-mono text-[#FDBA8C] animate-pulse">
              Retrieving RHP passages, aligning page bounding boxes &amp; auditing numeric claims...
            </div>
          )}

          {history.map((item, idx) => (
            <div key={idx} className="space-y-2.5">
              {/* User Question Bubble */}
              <div className="flex justify-end">
                <div className="max-w-[85%] px-3.5 py-2 rounded-2xl rounded-br-sm bg-[#42265E] border border-purple-400/25 text-xs font-semibold text-white">
                  {item.question}
                </div>
              </div>

              {/* Assistant Verified Answer Card */}
              <div className="rounded-2xl border border-white/10 bg-[#14141D] p-4 space-y-3">
                {item.governance_blocked ? (
                  <div className="p-3.5 rounded-xl bg-[#EC691F]/12 border border-[#EC691F]/45 text-xs space-y-1.5">
                    <div className="font-bold font-mono text-[11px] flex items-center gap-1.5 text-[#FDBA8C]">
                      <ShieldAlert className="w-4 h-4 text-[#EC691F]" /> ZERO AUTO-DECISIONS GOVERNANCE GUARD
                    </div>
                    <p className="leading-relaxed text-zinc-200">{item.answer}</p>
                  </div>
                ) : (
                  <div className="text-xs leading-relaxed text-zinc-200 space-y-1.5">
                    {item.answer.split(/(?<=\.)\s+(?=\[)/).map((chunk, ci) => (
                      <p key={ci}>{chunk}</p>
                    ))}
                  </div>
                )}

                {/* Claim Verifier & Engine Telemetry */}
                <div className="flex flex-wrap items-center justify-between gap-2 text-[10.5px] font-mono pt-1">
                  <span
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md font-semibold ${
                      item.claim_verifier_passed
                        ? "bg-emerald-500/15 border border-emerald-500/30 text-emerald-300"
                        : "bg-amber-500/15 border border-amber-500/30 text-amber-300"
                    }`}
                  >
                    {item.claim_verifier_passed ? (
                      <>
                        <CheckCircle2 className="w-3 h-3" /> Claim Verifier: 0 Unbound Digits
                      </>
                    ) : (
                      <>
                        <AlertTriangle className="w-3 h-3" /> Stripped {item.unbound_stripped.length} Unbound Claim(s)
                      </>
                    )}
                  </span>
                  <span className="text-zinc-500">
                    {item.engine_used} · {item.latency_ms}ms
                  </span>
                </div>

                {/* Inline Source Evidence Cards with Jump to PDF */}
                {item.citations.length > 0 && (
                  <div className="pt-2.5 border-t border-white/10 space-y-2">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400 flex items-center gap-1.5">
                      <BookOpen className="w-3 h-3 text-[#EC691F]" /> Cited RHP Passages (Click to Highlight in PDF)
                    </div>
                    <div className="space-y-1.5">
                      {item.citations.map((cit, ci) => (
                        <button
                          key={`${cit.doc_id}-${cit.pdf_page}-${ci}`}
                          onClick={() => onJumpToCitation(cit)}
                          className="w-full text-left p-2.5 rounded-xl bg-[#1A1A24] hover:bg-[#222230] border border-white/10 hover:border-[#EC691F]/50 transition-colors space-y-1 group"
                        >
                          <div className="flex items-center justify-between text-[10.5px] font-mono">
                            <span className="font-bold text-[#FDBA8C]">
                              {cit.detected_type} · Printed p.{cit.printed_page} (PDF {cit.pdf_page})
                            </span>
                            <span className="inline-flex items-center gap-1 text-[#EC691F] font-semibold group-hover:underline">
                              Jump &amp; Highlight <ExternalLink className="w-3 h-3" />
                            </span>
                          </div>
                          {cit.snippet && (
                            <div className="text-[11px] text-zinc-400 line-clamp-2 italic">
                              “{cit.snippet}”
                            </div>
                          )}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          ))}

          {!loading && history.length === 0 && (
            <div className="p-8 rounded-2xl border border-dashed border-white/10 text-center space-y-2">
              <Sparkles className="w-6 h-6 mx-auto text-[#EC691F]" />
              <div className="text-xs font-bold text-white">Audit-Grade Prospectus Q&amp;A</div>
              <p className="text-[11px] text-zinc-400 max-w-sm mx-auto leading-relaxed">
                Select a diligence prompt above or ask any question below. Numeric claims are checked by the Claim Verifier against extracted facts and linked to cited PDF pages when available.
              </p>
            </div>
          )}
        </div>

        {/* Input Composer */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submitQuestion(question);
          }}
          className="p-3.5 border-t border-white/10 bg-[#12121A] flex gap-2"
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask about cash flows, litigation, order book, risks..."
            className="flex-1 px-3.5 py-2 rounded-xl bg-[#09090D] border border-white/15 focus:border-[#EC691F] text-xs text-white placeholder:text-zinc-500 outline-none"
          />
          <button
            type="submit"
            disabled={loading || !question.trim()}
            className="px-4 py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white text-xs font-bold flex items-center gap-1.5 transition-colors"
          >
            <Send className="w-3.5 h-3.5" /> Ask
          </button>
        </form>
      </aside>
    </div>
  );
};
