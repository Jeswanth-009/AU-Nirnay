import React, { useState } from "react";
import {
  AlertTriangle,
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
  appMode: string;
  isDark: boolean;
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
  appMode,
  isDark,
  onClose,
  onJumpToCitation,
}) => {
  const isSandbox = appMode === "SANDBOX";
  const [question, setQuestion] = useState("");
  const [useLlm, setUseLlm] = useState(!isSandbox);
  React.useEffect(() => {
    setUseLlm(appMode !== "SANDBOX");
  }, [appMode]);
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState<CopilotResponse[]>([]);
  const [error, setError] = useState<string | null>(null);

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

  const panelBg = isDark
    ? "bg-[#0F172A] border-slate-800 text-slate-100"
    : "bg-white border-slate-200 text-slate-900";
  const cardBg = isDark
    ? "bg-[#111827] border-slate-800"
    : "bg-slate-50 border-slate-200";
  const inputBg = isDark
    ? "bg-slate-950 border-slate-700 text-slate-100"
    : "bg-white border-slate-300 text-slate-900";
  const muted = isDark ? "text-slate-400" : "text-slate-500";

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-[1px]">
      <div className="flex-1" onClick={onClose} />
      <aside className={`w-full max-w-lg h-full border-l shadow-2xl flex flex-col ${panelBg}`}>
        {/* Drawer Header */}
        <div className={`px-4 py-3 border-b flex items-center justify-between ${isDark ? "border-slate-800" : "border-slate-200"}`}>
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-[#6B1D57] text-white flex items-center justify-center">
              <Sparkles className="w-4 h-4" />
            </div>
            <div>
              <div className="text-sm font-bold leading-tight">Ask the RHP — Citation Copilot</div>
              <div className={`text-[11px] font-mono ${muted}`}>
                {issuerName} · Claim-Verified · Zero Auto-Decisions
              </div>
            </div>
          </div>
          <button onClick={onClose} className={`p-1 rounded hover:bg-slate-500/15 ${muted}`}>
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Suggested Prompts Strip */}
        <div className={`px-4 py-3 border-b space-y-2 ${isDark ? "border-slate-800 bg-[#111827]/70" : "border-slate-200 bg-slate-50/80"}`}>
          <div className="flex items-center justify-between">
            <span className={`text-[10px] font-semibold uppercase tracking-wider ${muted}`}>
              Quick Banker Diligence Prompts
            </span>
            <label className={`flex items-center gap-1.5 text-[11px] font-mono ${muted}`}>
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
                className={`text-left text-[11px] px-2.5 py-1 rounded-full border transition hover:border-[#6B1D57] disabled:opacity-40 ${
                  isDark ? "bg-slate-900 border-slate-700 text-slate-200" : "bg-white border-slate-300 text-slate-700"
                }`}
              >
                {p}
              </button>
            ))}
          </div>
        </div>

        {/* Response Stream */}
        <div className="flex-1 overflow-auto p-4 space-y-3">
          {error && (
            <div className="p-3 rounded-lg bg-rose-500/15 border border-rose-500/40 text-xs font-mono text-rose-600 dark:text-rose-300">
              {error}
            </div>
          )}

          {loading && (
            <div className={`p-4 rounded-xl border text-xs font-mono animate-pulse ${cardBg}`}>
              Indexing RHP pages, retrieving evidence &amp; auditing numeric claims...
            </div>
          )}

          {history.map((item, idx) => (
            <div key={idx} className={`rounded-xl border p-3.5 space-y-2.5 ${cardBg}`}>
              <div className="text-xs font-bold text-[#6B1D57] dark:text-amber-300">
                Q: {item.question}
              </div>

              {item.governance_blocked ? (
                <div className="p-2.5 rounded-lg bg-amber-500/15 border border-amber-500/40 text-xs space-y-1">
                  <div className="font-bold font-mono text-[11px] flex items-center gap-1.5 text-amber-700 dark:text-amber-300">
                    <ShieldAlert className="w-3.5 h-3.5" /> ZERO AUTO-DECISIONS GUARD TRIGGERED
                  </div>
                  <p className="leading-relaxed">{item.answer}</p>
                </div>
              ) : (
                <p className="text-xs leading-relaxed whitespace-pre-wrap">{item.answer}</p>
              )}

              {/* Claim Verifier & Engine Telemetry */}
              <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono pt-1">
                <span
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded font-semibold ${
                    item.claim_verifier_passed
                      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                      : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                  }`}
                >
                  {item.claim_verifier_passed ? (
                    <>
                      <CheckCircle2 className="w-3 h-3" /> Claim Verifier: PASS · 0 Unbound Digits
                    </>
                  ) : (
                    <>
                      <AlertTriangle className="w-3 h-3" /> Filtered {item.unbound_stripped.length} Unbound Claim(s)
                    </>
                  )}
                </span>
                <span className={muted}>
                  {item.engine_used} · {item.latency_ms}ms
                </span>
              </div>

              {/* Clickable PDF Citation Chips */}
              {item.citations.length > 0 && (
                <div className={`pt-2 border-t space-y-1.5 ${isDark ? "border-slate-800" : "border-slate-200"}`}>
                  <div className={`text-[10px] font-semibold uppercase tracking-wider ${muted}`}>
                    Clickable PDF Citations (Jumps &amp; Highlights Source)
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {item.citations.map((cit, ci) => (
                      <button
                        key={`${cit.doc_id}-${cit.pdf_page}-${ci}`}
                        onClick={() => onJumpToCitation(cit)}
                        title={cit.snippet}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-[#6B1D57]/10 hover:bg-[#6B1D57] hover:text-white text-[#6B1D57] dark:text-fuchsia-200 border border-[#6B1D57]/30 text-[11px] font-mono font-semibold transition-colors"
                      >
                        {cit.detected_type} p.{cit.printed_page} (PDF {cit.pdf_page})
                        <ExternalLink className="w-3 h-3" />
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ))}

          {!loading && history.length === 0 && (
            <div className={`p-6 rounded-xl border border-dashed text-center space-y-1.5 ${cardBg}`}>
              <Sparkles className="w-5 h-5 mx-auto text-[#6B1D57] dark:text-amber-400" />
              <div className="text-xs font-bold">Audit-Grade RHP Q&amp;A</div>
              <p className={`text-[11px] ${muted}`}>
                Click any prompt above or ask a diligence question below. Every number is verified against the ingested RHP and linked directly to its PDF page.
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
          className={`p-3 border-t flex gap-2 ${isDark ? "border-slate-800" : "border-slate-200"}`}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask about cash flows, litigation, order book, risks..."
            className={`flex-1 px-3 py-2 rounded-lg border text-xs ${inputBg}`}
          />
          <button
            type="submit"
            disabled={loading || !question.trim()}
            className="px-3.5 py-2 rounded-lg bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white text-xs font-semibold flex items-center gap-1"
          >
            <Send className="w-3.5 h-3.5" /> Ask
          </button>
        </form>
      </aside>
    </div>
  );
};
