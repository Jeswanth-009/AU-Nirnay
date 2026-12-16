import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  Database,
  Download,
  Edit3,
  Eye,
  FileCheck,
  FileSpreadsheet,
  FileText,
  GitCompare,
  LayoutDashboard,
  Lock,
  MessageSquare,
  Moon,
  Play,
  Plus,
  RefreshCw,
  ScanLine,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
  Sun,
  Upload,
  X,
} from "lucide-react";
import {
  API_BASE,
  fetchDeals,
  fetchSummary,
  fetchVersionDiff,
  postJson,
  uploadDocument,
  type ActorRole,
  type CopilotCitation,
  type DealListItem,
  type DealSummary,
  type LineageField,
  type MetricItem,
  type VersionDiffResponse,
} from "./api";
import { DealOverview } from "./components/DealOverview";
import { JudgeTourBar } from "./components/JudgeTourBar";
import { PdfSourceViewer } from "./components/PdfSourceViewer";
import { RhpCopilotDrawer } from "./components/RhpCopilotDrawer";

type ScreenId = 0 | 1 | 2 | 3 | 4 | 5;

const FRIENDLY_STATUS: Record<string, { label: string; tone: "ok" | "warn" | "err" }> = {
  OK: { label: "Verified", tone: "ok" },
  NEG_DENOM_NM: { label: "Masked (NM)", tone: "warn" },
  MISSING_INPUT: { label: "Pending Source", tone: "err" },
  PERIOD_MISMATCH_BLOCKED: { label: "Period Guard Active", tone: "ok" },
  BASIS_MISMATCH_BLOCKED: { label: "Basis Guard Active", tone: "ok" },
  DISCLOSURE_DATE_LAG: { label: "Refresh Before IC", tone: "warn" },
  CURRENT: { label: "Current", tone: "ok" },
};

export default function App() {
  const [deals, setDeals] = useState<DealListItem[]>([]);
  const [dealId, setDealId] = useState<string>("TONBO-2026");
  const [summary, setSummary] = useState<DealSummary | null>(null);
  const [screen, setScreen] = useState<ScreenId>(0);
  const [isDark, setIsDark] = useState<boolean>(false);
  const [exportOpen, setExportOpen] = useState<boolean>(false);
  const [copilotOpen, setCopilotOpen] = useState<boolean>(false);
  const [showTour, setShowTour] = useState<boolean>(false);
  const [backendReady, setBackendReady] = useState<boolean>(false);
  const [wakeElapsedSec, setWakeElapsedSec] = useState<number>(0);
  const [wakeTimedOut, setWakeTimedOut] = useState<boolean>(false);
  const [wakeAttempt, setWakeAttempt] = useState<number>(0);

  const [role, setRole] = useState<ActorRole>("MAKER");
  const [actorId, setActorId] = useState("maker_dcm_01");
  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);

  // Financials & PDF Lineage state
  const [selectedMetric, setSelectedMetric] = useState<MetricItem | null>(null);
  const [activeField, setActiveField] = useState<LineageField | null>(null);
  const [showFormulaProof, setShowFormulaProof] = useState<boolean>(false);
  const [commentText, setCommentText] = useState("");
  const [overrideTarget, setOverrideTarget] = useState<LineageField | null>(null);
  const [overrideVal, setOverrideVal] = useState("");
  const [overrideReason, setOverrideReason] = useState("");

  // Data Room & Pipeline state
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadType, setUploadType] = useState("AUTO");
  const [uploadConf, setUploadConf] = useState("PUBLIC");
  const [uploadTs, setUploadTs] = useState("");
  const [pipelineRunning, setPipelineRunning] = useState(false);
  const [pipelineUseLlm, setPipelineUseLlm] = useState(false);
  const [pipelineReingest, setPipelineReingest] = useState(false);
  const [lastPipelineMsg, setLastPipelineMsg] = useState<string>("");

  const [showNewDeal, setShowNewDeal] = useState(false);
  const [newDealId, setNewDealId] = useState("");
  const [newIssuer, setNewIssuer] = useState("");
  const [newAsOf, setNewAsOf] = useState("2026-12-15");
  const [newProfile, setNewProfile] = useState<"MAINBOARD" | "SME">("MAINBOARD");

  const [bidCr, setBidCr] = useState("25.00");
  const [bidPrice, setBidPrice] = useState("");
  const [bidRoute, setBidRoute] = useState<"QIB_NON_ANCHOR" | "ANCHOR">("QIB_NON_ANCHOR");
  const [slWaiver, setSlWaiver] = useState(false);

  // OCR, Policy & Diff state
  const [ocrValues, setOcrValues] = useState<Record<string, string>>({});
  const [ocrReasons, setOcrReasons] = useState<Record<string, string>>({});
  const [exReason, setExReason] = useState<Record<string, string>>({});
  const [regenReason, setRegenReason] = useState("Applied reviewer overrides and recompiled verified workbook & IC Note");
  const [approveNote, setApproveNote] = useState("4-Eyes Checker verification complete; all parity and audit gates confirmed.");
  const [diffFromVer, setDiffFromVer] = useState("v1.0");
  const [diffToVer, setDiffToVer] = useState("v1.0");
  const [diffResult, setDiffResult] = useState<VersionDiffResponse | null>(null);

  const isReadOnly = role === "AUDITOR_READONLY";

  const showToast = (kind: "ok" | "err", msg: string) => {
    setToast({ kind, msg });
    setTimeout(() => setToast(null), 5500);
  };

  const reloadDealsList = async () => {
    try {
      setDeals(await fetchDeals());
    } catch {
      // ignore
    }
  };

  const reload = async (targetDealId = dealId, targetRole = role) => {
    try {
      const [data, list] = await Promise.all([fetchSummary(targetDealId, targetRole), fetchDeals()]);
      setSummary(data);
      if (data.app_mode === "SANDBOX") setShowTour(true);
      setDeals(list);
      setBidCr(data.deal.proposed_bid_cr || "25.00");
      setBidPrice(data.deal.bid_price || "");
      setBidRoute(data.deal.bid_route === "ANCHOR" ? "ANCHOR" : "QIB_NON_ANCHOR");
      setSlWaiver(Boolean(data.deal.stop_loss_waiver));
      setDiffToVer(data.deal.current_version);
      if (data.versions && data.versions.length >= 2) {
        setDiffFromVer(data.versions[data.versions.length - 1].version);
      } else {
        setDiffFromVer("v1.0");
      }

      setSelectedMetric((prev) => {
        const match = prev ? data.metrics.find((m) => m.metric_code === prev.metric_code) : null;
        const chosen = match || data.metrics.find((m) => m.lineage_fields.length > 0) || data.metrics[0] || null;
        setActiveField(chosen ? chosen.lineage_fields[0] || null : null);
        return chosen;
      });
    } catch (e: any) {
      showToast("err", e.message || "Failed to connect to FastAPI backend");
    }
  };

  useEffect(() => {
    let cancelled = false;
    setBackendReady(false);
    setWakeTimedOut(false);
    setWakeElapsedSec(0);
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      if (!cancelled) {
        const sec = Math.floor((Date.now() - startedAt) / 1000);
        setWakeElapsedSec(sec);
        if (sec >= 75) {
          setWakeTimedOut(true);
        }
      }
    }, 1000);

    const pollHealth = async () => {
      while (!cancelled) {
        const elapsed = (Date.now() - startedAt) / 1000;
        if (elapsed >= 75) {
          if (!cancelled) setWakeTimedOut(true);
          break;
        }
        try {
          const ctrl = new AbortController();
          const abortId = window.setTimeout(() => ctrl.abort(), 5000);
          const res = await fetch(`${API_BASE}/api/v1/health`, { signal: ctrl.signal });
          window.clearTimeout(abortId);
          if (res.ok) {
            if (!cancelled) {
              setBackendReady(true);
              setWakeTimedOut(false);
            }
            break;
          }
        } catch {
          // Backend still waking up on cold start — retry shortly
        }
        await new Promise((r) => window.setTimeout(r, 2500));
      }
    };

    void pollHealth();
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [wakeAttempt]);

  useEffect(() => {
    if (role === "MAKER") setActorId("maker_dcm_01");
    else if (role === "CHECKER") setActorId("checker_dcm_02");
    else setActorId("auditor_ro_01");
    setOverrideTarget(null);

    if (!backendReady) return;
    (async () => {
      try {
        const list = await fetchDeals();
        setDeals(list);
        const target = list.some((d) => d.deal_id === dealId) ? dealId : list[0]?.deal_id || dealId;
        if (target !== dealId) {
          setDealId(target);
          return;
        }
        await reload(target, role);
      } catch (e: any) {
        showToast("err", e.message || "Failed to connect to FastAPI backend");
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dealId, role, backendReady]);

  useEffect(() => {
    if (screen !== 1 || !summary || summary.metrics.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "j" || e.key === "k") {
        const idx = summary.metrics.findIndex((m) => m.metric_code === selectedMetric?.metric_code);
        const nextIdx = e.key === "j" ? Math.min(summary.metrics.length - 1, idx + 1) : Math.max(0, idx - 1);
        const next = summary.metrics[nextIdx];
        if (next) {
          setSelectedMetric(next);
          setActiveField(next.lineage_fields[0] || null);
          setOverrideTarget(null);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [screen, summary, selectedMetric]);

  const jumpToMetric = (code: string) => {
    if (!summary) return;
    const target = summary.metrics.find((m) => m.metric_code === code) || summary.metrics[0];
    if (target) {
      setSelectedMetric(target);
      setActiveField(target.lineage_fields[0] || null);
      setOverrideTarget(null);
      setScreen(1);
    }
  };

  const metricComments = useMemo(() => {
    if (!summary || !selectedMetric) return [];
    return summary.comments.filter((c) => c.target_id === selectedMetric.metric_code);
  }, [summary, selectedMetric]);

  const pendingOverrides = useMemo(() => {
    if (!summary?.overrides) return [];
    const curVer = summary.deal.current_version;
    return summary.overrides.filter((o) => o.version !== curVer && o.version > curVer);
  }, [summary]);

  // Theme tokens (AU Bank Plum #6B1D57 + Gold #D97706)
  const shellBg = isDark ? "bg-[#0B0F19] text-slate-100" : "bg-[#F8FAFC] text-slate-900";
  const headerBg = isDark ? "bg-[#0F172A] border-slate-800" : "bg-white border-slate-200";
  const railBg = isDark ? "bg-[#0F172A] border-slate-800" : "bg-white border-slate-200";
  const cardBg = isDark ? "bg-[#111827] border-slate-800" : "bg-white border-slate-200 shadow-sm";
  const subBg = isDark ? "bg-slate-900/70 border-slate-800" : "bg-slate-50 border-slate-200";
  const inputBg = isDark
    ? "bg-slate-950 border-slate-700 text-slate-100"
    : "bg-white border-slate-300 text-slate-900";
  const muted = isDark ? "text-slate-400" : "text-slate-500";

  if (!summary) {
    const step2Done = backendReady;
    return (
      <div className={`min-h-screen flex items-center justify-center p-6 ${shellBg}`}>
        <div className={`w-full max-w-md rounded-2xl border p-6 space-y-5 ${cardBg}`}>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-[#6B1D57] flex items-center justify-center text-white font-bold text-sm tracking-wider shadow-sm">
              AU
            </div>
            <div>
              <div className="text-base font-bold tracking-tight">AU NIRNAY</div>
              <div className={`text-xs ${muted}`}>Institutional IPO Appraisal &amp; Governance Workbench</div>
            </div>
          </div>

          <div className={`p-3.5 rounded-xl border space-y-2.5 text-xs ${subBg}`}>
            <div className="flex items-center justify-between font-mono">
              <span className="font-semibold text-[#6B1D57] dark:text-amber-300">
                {wakeTimedOut
                  ? "Backend Response Delayed"
                  : backendReady
                    ? "Connection Established"
                    : "Waking Cloud Appraisal Engine..."}
              </span>
              <span className={muted}>{wakeElapsedSec}s</span>
            </div>

            {!wakeTimedOut && (
              <div className="w-full h-1.5 rounded-full bg-slate-200 dark:bg-slate-800 overflow-hidden">
                <div
                  className="h-full bg-[#6B1D57] transition-all duration-700"
                  style={{ width: `${backendReady ? 100 : Math.min(92, Math.max(18, wakeElapsedSec * 1.6))}%` }}
                />
              </div>
            )}

            <div className="space-y-1.5 pt-1 font-mono text-[11px]">
              <div className="flex items-center gap-2 text-emerald-600 dark:text-emerald-400">
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                <span>1. Workbench shell initialized</span>
              </div>
              <div className={`flex items-center gap-2 ${step2Done ? "text-emerald-600 dark:text-emerald-400" : ""}`}>
                <RefreshCw className={`w-3.5 h-3.5 shrink-0 ${step2Done ? "" : "animate-spin text-[#D97706]"}`} />
                <span>
                  {step2Done
                    ? "2. Appraisal API & LibreOffice parity service online"
                    : "2. Establishing connection to backend container (cold start ~30–50s)..."}
                </span>
              </div>
              <div className={`flex items-center gap-2 ${muted}`}>
                <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                <span>3. Verifying SHA-256 audit chain &amp; loading deal state</span>
              </div>
            </div>
          </div>

          {wakeTimedOut ? (
            <div className="space-y-2.5 text-xs">
              <p className={muted}>
                The cloud sandbox took longer than 75 seconds to respond. Click below to retry the handshake.
              </p>
              <button
                onClick={() => setWakeAttempt((n) => n + 1)}
                className="w-full py-2 rounded-lg bg-[#6B1D57] hover:bg-[#581647] text-white font-semibold"
              >
                Retry Backend Connection
              </button>
            </div>
          ) : (
            <p className={`text-[11px] leading-relaxed ${muted}`}>
              Free cloud containers automatically pause after 15 minutes of inactivity and wake on your visit. No action needed—your workspace will open automatically.
            </p>
          )}
        </div>
      </div>
    );
  }

  const dealProfile = summary.deal.profile || "MAINBOARD";
  const openExceptionsCount = summary.exceptions.filter((e) => e.adjudication_status === "OPEN").length;
  const openOcrCount = summary.ocr_items.filter((o) => o.validation_status === "NEEDS_REVIEW").length;
  const icSections = summary.ic_sections || [];
  const approvedSections = icSections.filter((s) => s.reviewer_status === "APPROVED").length;
  const versionList = summary.versions || [];

  const navItems: Array<{ id: ScreenId; label: string; icon: React.ReactNode; badge?: string }> = [
    { id: 0, label: "Deal Tear Sheet", icon: <LayoutDashboard className="w-4 h-4" /> },
    { id: 1, label: "Financials & PDF", icon: <FileSpreadsheet className="w-4 h-4" />, badge: String(summary.metrics.length) },
    { id: 2, label: "Data Room & Bid", icon: <Database className="w-4 h-4" />, badge: String(summary.documents.length) },
    { id: 3, label: "OCR Queue", icon: <ScanLine className="w-4 h-4" />, badge: openOcrCount > 0 ? `${openOcrCount}` : undefined },
    { id: 4, label: "Policy & 4-Eyes", icon: <ShieldCheck className="w-4 h-4" />, badge: openExceptionsCount > 0 ? `${openExceptionsCount}` : undefined },
    { id: 5, label: "IC Note Preview", icon: <BookOpen className="w-4 h-4" />, badge: `${approvedSections}/9` },
  ];

  return (
    <div className={`min-h-screen flex flex-col ${shellBg}`}>
      {/* Clean Institutional Header */}
      <header className={`h-14 px-4 border-b flex items-center justify-between gap-3 sticky top-0 z-30 ${headerBg}`}>
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="w-8 h-8 rounded-lg bg-[#6B1D57] flex items-center justify-center text-white font-bold text-xs tracking-wider shadow-sm">
              AU
            </div>
            <div className="hidden sm:block">
              <div className="text-sm font-bold tracking-tight leading-none">AU NIRNAY</div>
              <div className={`text-[10px] font-medium ${muted}`}>IPO Appraisal Workbench</div>
            </div>
          </div>

          <div className={`h-5 w-px ${isDark ? "bg-slate-800" : "bg-slate-200"}`} />

          <select
            value={dealId}
            onChange={(e) => {
              setSelectedMetric(null);
              setActiveField(null);
              setOverrideTarget(null);
              setDiffResult(null);
              setDealId(e.target.value);
            }}
            className={`px-2.5 py-1.5 rounded-md border text-xs font-semibold max-w-[230px] ${inputBg}`}
          >
            {deals.map((d) => (
              <option key={d.deal_id} value={d.deal_id}>
                {d.issuer_name} ({d.deal_id})
              </option>
            ))}
          </select>

          <button
            disabled={isReadOnly}
            onClick={() => setShowNewDeal(true)}
            className="flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-[#6B1D57]/10 hover:bg-[#6B1D57]/20 disabled:opacity-40 text-[#6B1D57] dark:text-fuchsia-300 border border-[#6B1D57]/30 text-xs font-semibold shrink-0"
          >
            <Plus className="w-3.5 h-3.5" /> New Deal
          </button>

          <div className="hidden xl:flex items-center gap-1.5 font-mono text-[11px]">
            <span className={`px-2 py-0.5 rounded border ${subBg}`}>{summary.deal.current_version}</span>
            <span className="px-2 py-0.5 rounded bg-[#6B1D57]/10 text-[#6B1D57] dark:text-fuchsia-300 border border-[#6B1D57]/25">
              {dealProfile}
            </span>
            <span
              className={`px-2 py-0.5 rounded font-bold border ${
                summary.deal.overall_policy_status === "PASS"
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
                  : "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30"
              }`}
            >
              {summary.deal.overall_policy_status}
            </span>
            {summary.app_mode === "SANDBOX" && (
              <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/40 font-bold">
                PUBLIC SANDBOX
              </span>
            )}
          </div>
        </div>

        {/* Right Controls: Role Switcher, Theme Toggle, Single Export Dropdown */}
        <div className="flex items-center gap-2 shrink-0">
          {pendingOverrides.length > 0 && !isReadOnly && (
            <button
              onClick={() => setScreen(4)}
              className="hidden md:inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-amber-500/15 border border-amber-500/40 text-amber-700 dark:text-amber-300 text-xs font-semibold"
            >
              {pendingOverrides.length} Pending Override(s)
            </button>
          )}

          <button
            onClick={() => setShowTour((v) => !v)}
            className={`hidden md:inline-flex items-center gap-1 px-2 py-1.5 rounded-md border text-xs font-semibold ${inputBg}`}
          >
            <Compass className="w-3.5 h-3.5 text-[#6B1D57] dark:text-amber-400" /> Tour
          </button>

          <button
            onClick={() => setCopilotOpen(true)}
            className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-md bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/40 text-amber-700 dark:text-amber-300 text-xs font-semibold"
          >
            <Sparkles className="w-3.5 h-3.5" /> Ask RHP
          </button>

          <select
            value={role}
            onChange={(e) => setRole(e.target.value as ActorRole)}
            className={`px-2.5 py-1.5 rounded-md border text-xs font-mono font-medium ${inputBg}`}
          >
            <option value="MAKER">Maker (maker_dcm_01)</option>
            <option value="CHECKER">Checker (checker_dcm_02)</option>
            <option value="AUDITOR_READONLY">Auditor Read-Only</option>
          </select>

          <button
            onClick={() => setIsDark(!isDark)}
            title={isDark ? "Switch to Institutional Light Mode" : "Switch to Dark Mode"}
            className={`p-1.5 rounded-md border ${inputBg}`}
          >
            {isDark ? <Sun className="w-4 h-4 text-amber-400" /> : <Moon className="w-4 h-4 text-[#6B1D57]" />}
          </button>

          {/* Single Clean Export Pack Dropdown */}
          <div className="relative">
            <button
              onClick={() => setExportOpen((o) => !o)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#6B1D57] hover:bg-[#581647] text-white text-xs font-semibold shadow-sm"
            >
              <Download className="w-3.5 h-3.5" /> Export Pack <ChevronDown className="w-3.5 h-3.5" />
            </button>
            {exportOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setExportOpen(false)} />
                <div
                  className={`absolute right-0 mt-1.5 w-64 rounded-xl border shadow-xl z-40 py-1.5 ${
                    isDark ? "bg-[#111827] border-slate-700" : "bg-white border-slate-200"
                  }`}
                >
                  <div className={`px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider border-b ${muted} ${isDark ? "border-slate-800" : "border-slate-100"}`}>
                    Appraisal Pack ({summary.deal.current_version})
                  </div>
                  {[
                    { key: "excel", title: "Financial Model (.xlsx)", desc: "8-tab workbook · LibreOffice parity verified" },
                    { key: "ic_note_pdf", title: "IC Appraisal Note (.pdf)", desc: "10-section memo with embedded charts" },
                    { key: "ic_note", title: "IC Appraisal Note (.docx)", desc: "Editable Word version (Sec. 10 blank)" },
                    { key: "exceptions", title: "Exception Report (.xlsx)", desc: "4-tab conflicts, overrides & OCR log" },
                    { key: "audit_csv", title: "Audit Trail (.csv)", desc: `SHA-256 chain (${summary.audit_chain.total} events)` },
                  ].map((item) => (
                    <a
                      key={item.key}
                      href={`${API_BASE}/api/v1/deals/${dealId}/download/${item.key}`}
                      onClick={() => setExportOpen(false)}
                      className={`block px-3 py-2 transition-colors ${isDark ? "hover:bg-slate-800" : "hover:bg-slate-50"}`}
                    >
                      <div className="text-xs font-semibold">{item.title}</div>
                      <div className={`text-[10.5px] ${muted}`}>{item.desc}</div>
                    </a>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      </header>

      <JudgeTourBar
        visible={showTour}
        appMode={summary.app_mode}
        isDark={isDark}
        onDismiss={() => setShowTour(false)}
        onStepPdfLineage={() => {
          const hasM21 = summary.metrics.some((m) => m.metric_code === "M-21" && m.lineage_fields.length > 0);
          jumpToMetric(hasM21 ? "M-21" : "M-03");
          showToast("ok", "Tour 1/3: Highlighted verified PDF cell on the right. Expand 'Inspect Excel Formula & Parity Proof' to view LibreOffice verification.");
        }}
        onStepCopilot={() => {
          setCopilotOpen(true);
          showToast("ok", "Tour 2/3: Click 'Should AU Bank bid?' to test the Zero Auto-Decisions Guard, or ask any diligence question and click a [RHP p.xxx] chip.");
        }}
        onStepGovernance={() => {
          setScreen(4);
          showToast("ok", "Tour 3/3: Toggle 'Universal Bank Transition' under Policy-as-Code, test Maker vs. Checker 4-Eyes sign-off, or switch to Auditor Read-Only.");
        }}
      />

      {/* Read-Only Banner */}
      {isReadOnly && (
        <div className="px-4 py-1.5 bg-[#6B1D57] text-white text-xs font-mono flex items-center justify-between">
          <span className="flex items-center gap-2">
            <Eye className="w-3.5 h-3.5" />
            AUDITOR_READONLY — All writes disabled (HTTP 403 enforced); RESTRICTED documents &amp; internal CME balances masked.
          </span>
          <span>SHA-256 Chain Verifiable</span>
        </div>
      )}

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 max-w-md px-4 py-2.5 rounded-lg border shadow-lg text-xs font-mono flex items-center gap-3 ${
            toast.kind === "ok"
              ? "bg-emerald-950 border-emerald-500 text-emerald-100"
              : "bg-rose-950 border-rose-500 text-rose-100"
          }`}
        >
          <span>{toast.msg}</span>
          <button onClick={() => setToast(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Body: Slim Left Sidebar + Main Workspace */}
      <div className="flex flex-1 min-h-0">
        <aside className={`w-52 shrink-0 border-r flex flex-col justify-between py-3 px-2.5 ${railBg}`}>
          <nav className="space-y-1">
            {navItems.map((item) => {
              const active = screen === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setScreen(item.id)}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-semibold transition-colors ${
                    active
                      ? "bg-[#6B1D57] text-white shadow-sm"
                      : isDark
                      ? "text-slate-300 hover:bg-slate-800/80"
                      : "text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    {item.icon}
                    {item.label}
                  </span>
                  {item.badge && (
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-mono ${
                        active
                          ? "bg-white/20 text-white"
                          : isDark
                          ? "bg-slate-800 text-slate-300"
                          : "bg-slate-200/80 text-slate-700"
                      }`}
                    >
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Compact Trust Footer inside Sidebar */}
          <div className={`p-2.5 rounded-lg border text-[10.5px] font-mono space-y-1 ${subBg}`}>
            <div className="flex items-center justify-between">
              <span className={muted}>Formula Parity</span>
              <span className="text-emerald-600 dark:text-emerald-400 font-bold">
                {summary.parity_summary.passed}/{summary.parity_summary.total}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className={muted}>Audit Chain</span>
              <span className={summary.audit_chain.intact ? "text-emerald-600 dark:text-emerald-400 font-bold" : "text-rose-500 font-bold"}>
                {summary.audit_chain.intact ? `INTACT (${summary.audit_chain.total})` : "TAMPERED"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className={muted}>Sign-Off</span>
              <span className="font-semibold truncate max-w-[90px]">{summary.deal.approval_status}</span>
            </div>
          </div>
        </aside>

        <main className="flex-1 min-w-0 overflow-auto">
          {/* SCREEN 0: EXECUTIVE DEAL TEAR SHEET (U-04 + U-05) */}
          {screen === 0 && (
            <DealOverview
              summary={summary}
              isDark={isDark}
              onJumpToMetric={jumpToMetric}
              onOpenScreen={(s) => setScreen(s)}
            />
          )}

          {/* SCREEN 1: FINANCIALS & PDF LINEAGE WITH PROGRESSIVE DISCLOSURE (U-06) */}
          {screen === 1 && (
            <div className="grid grid-cols-12 min-h-0" style={{ height: "calc(100vh - 56px)" }}>
              {/* Left Pane: Clean Banker Metrics List + Collapsible Proof + Overrides + Comments */}
              <div className={`col-span-5 border-r flex flex-col min-h-0 ${isDark ? "border-slate-800 bg-[#0D1320]" : "border-slate-200 bg-white"}`}>
                <div className={`px-3.5 py-2.5 border-b flex items-center justify-between text-xs ${isDark ? "border-slate-800 bg-[#111827]" : "border-slate-200 bg-slate-50"}`}>
                  <span className="font-bold">Verified Financial Metrics &amp; Guards</span>
                  <span className={`text-[11px] font-mono ${muted}`}>J / K to navigate</span>
                </div>

                <div className={`flex-1 overflow-auto divide-y ${isDark ? "divide-slate-800/70" : "divide-slate-100"}`}>
                  {summary.metrics.map((m) => {
                    const isSel = selectedMetric?.metric_code === m.metric_code;
                    const st = FRIENDLY_STATUS[m.exception_status] || { label: m.exception_status, tone: "warn" as const };
                    return (
                      <button
                        key={m.metric_id}
                        onClick={() => {
                          setSelectedMetric(m);
                          setActiveField(m.lineage_fields[0] || null);
                          setOverrideTarget(null);
                        }}
                        className={`w-full text-left px-3.5 py-2.5 transition-colors flex items-center justify-between gap-2 ${
                          isSel
                            ? isDark
                              ? "bg-[#6B1D57]/25 border-l-2 border-[#D97706]"
                              : "bg-[#6B1D57]/8 border-l-2 border-[#6B1D57]"
                            : isDark
                            ? "hover:bg-slate-900/60"
                            : "hover:bg-slate-50"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="text-xs font-semibold truncate">{m.metric_name}</div>
                          <div className={`text-[11px] truncate mt-0.5 ${muted}`}>{m.lineage_note}</div>
                        </div>
                        <div className="text-right shrink-0">
                          <div className="text-xs font-mono font-bold">{m.display_value}</div>
                          <div
                            className={`text-[10px] font-medium ${
                              st.tone === "ok"
                                ? "text-emerald-600 dark:text-emerald-400"
                                : st.tone === "err"
                                ? "text-rose-600 dark:text-rose-400"
                                : "text-amber-600 dark:text-amber-400"
                            }`}
                          >
                            {st.label}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>

                {selectedMetric && (
                  <div className={`border-t p-3.5 space-y-2.5 max-h-[50%] overflow-auto ${isDark ? "border-slate-800 bg-[#111827]" : "border-slate-200 bg-slate-50"}`}>
                    <div className="flex items-center justify-between gap-2">
                      <div className="text-xs font-bold truncate">{selectedMetric.metric_name}</div>
                      <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 font-semibold shrink-0">
                        LibreOffice: Exact Match
                      </span>
                    </div>

                    {/* Progressive Disclosure Accordion for Excel Formula & Audit Cell */}
                    <div className={`rounded-lg border ${cardBg}`}>
                      <button
                        onClick={() => setShowFormulaProof((v) => !v)}
                        className="w-full px-2.5 py-1.5 flex items-center justify-between text-[11px] font-medium"
                      >
                        <span className="flex items-center gap-1.5">
                          {showFormulaProof ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                          Inspect Excel Formula &amp; Parity Proof
                        </span>
                        <span className={`font-mono text-[10px] ${muted}`}>
                          {selectedMetric.sheet_target}!{selectedMetric.excel_cell}
                        </span>
                      </button>
                      {showFormulaProof && (
                        <div className={`px-2.5 pb-2.5 pt-1 border-t space-y-1 text-[10.5px] font-mono ${isDark ? "border-slate-800" : "border-slate-100"}`}>
                          <div className="text-[#6B1D57] dark:text-sky-300 break-all">{selectedMetric.formula_excel}</div>
                          <div className={muted}>
                            ID: {selectedMetric.metric_code} · Calc Value: {selectedMetric.libreoffice_value} · Δ = {selectedMetric.parity_delta}
                          </div>
                        </div>
                      )}
                    </div>

                    {/* Clickable Source Lineage Pills */}
                    <div className="space-y-1.5">
                      <div className={`text-[10px] font-semibold uppercase tracking-wider ${muted}`}>
                        Verified Source Inputs {isReadOnly ? "(Read-Only)" : "(Click to jump PDF · Pencil to override)"}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {selectedMetric.lineage_fields.map((lf) => {
                          const active = activeField?.field_id === lf.field_id;
                          const matchingOv = (summary.overrides || []).find(
                            (o) => o.field_name === lf.field_name && o.period === lf.period
                          );
                          return (
                            <div
                              key={lf.field_id}
                              className={`inline-flex items-center rounded-md border text-[11px] font-mono ${
                                active
                                  ? "bg-[#6B1D57] border-[#6B1D57] text-white"
                                  : isDark
                                  ? "bg-slate-900 border-slate-700 text-slate-200"
                                  : "bg-white border-slate-300 text-slate-800"
                              }`}
                            >
                              <button onClick={() => setActiveField(lf)} className="px-2 py-1">
                                {lf.field_name.replace(/_/g, " ")} ({lf.period}):{" "}
                                <span className="font-bold">{lf.raw_value}</span>{" "}
                                <span className="opacity-75">p.{lf.printed_page || lf.pdf_page}</span>
                                {matchingOv && <span className="ml-1 underline">→ {matchingOv.override_value}</span>}
                              </button>
                              {!isReadOnly && (
                                <button
                                  title="Override value for next version (raw source preserved)"
                                  onClick={() => {
                                    setOverrideTarget(lf);
                                    setOverrideVal(matchingOv ? matchingOv.override_value : lf.raw_value);
                                    setOverrideReason("");
                                  }}
                                  className={`px-1.5 py-1 border-l ${active ? "border-white/25 hover:bg-white/15" : isDark ? "border-slate-700 hover:bg-slate-800" : "border-slate-200 hover:bg-slate-100"}`}
                                >
                                  <Edit3 className="w-3 h-3" />
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    {/* Inline Immutable Field Override Drawer */}
                    {overrideTarget && !isReadOnly && (
                      <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/40 space-y-2 text-xs">
                        <div className="flex items-center justify-between font-mono">
                          <span className="font-bold text-amber-700 dark:text-amber-300">
                            Override {overrideTarget.field_name} ({overrideTarget.period})
                          </span>
                          <button onClick={() => setOverrideTarget(null)}><X className="w-3.5 h-3.5" /></button>
                        </div>
                        <div className="grid grid-cols-2 gap-2 text-[11px] font-mono">
                          <div className={`p-1.5 rounded border ${subBg}`}>
                            <div className={muted}>Original (Preserved)</div>
                            <div className="font-bold">{overrideTarget.raw_value} {overrideTarget.unit}</div>
                          </div>
                          <div>
                            <div className="text-amber-700 dark:text-amber-300 mb-0.5">Revised ({overrideTarget.unit})</div>
                            <input value={overrideVal} onChange={(e) => setOverrideVal(e.target.value)} className={`w-full px-2 py-1 rounded border ${inputBg}`} />
                          </div>
                        </div>
                        <input
                          value={overrideReason}
                          onChange={(e) => setOverrideReason(e.target.value)}
                          placeholder="Mandatory rationale (e.g., Price Band Ad / Corrigendum)..."
                          className={`w-full px-2 py-1.5 rounded border text-xs ${inputBg}`}
                        />
                        <button
                          disabled={!overrideVal.trim() || !overrideReason.trim()}
                          onClick={async () => {
                            try {
                              const res = await postJson(
                                `/api/v1/deals/${dealId}/overrides`,
                                {
                                  field_name: overrideTarget.field_name,
                                  period: overrideTarget.period,
                                  override_value: overrideVal.trim(),
                                  unit: overrideTarget.unit,
                                  reason: overrideReason.trim(),
                                },
                                actorId,
                                role
                              );
                              showToast("ok", `Override ${res.override_id} queued for ${res.applies_to_version}. Regenerate on Policy & 4-Eyes tab.`);
                              setOverrideTarget(null);
                              await reload();
                            } catch (e: any) {
                              showToast("err", e.message);
                            }
                          }}
                          className="w-full py-1.5 rounded bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white font-semibold text-xs"
                        >
                          Save Immutable Override
                        </button>
                      </div>
                    )}

                    {/* Threaded Reviewer Notes */}
                    <div className={`space-y-1.5 pt-2 border-t ${isDark ? "border-slate-800" : "border-slate-200"}`}>
                      <div className={`flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider ${muted}`}>
                        <MessageSquare className="w-3 h-3" /> Reviewer Notes ({metricComments.length})
                      </div>
                      {!isReadOnly && (
                        <div className="flex gap-1.5">
                          <input
                            value={commentText}
                            onChange={(e) => setCommentText(e.target.value)}
                            placeholder={`Add committee note on ${selectedMetric.metric_name}...`}
                            className={`flex-1 px-2.5 py-1.5 rounded-md border text-xs ${inputBg}`}
                          />
                          <button
                            disabled={!commentText.trim()}
                            onClick={async () => {
                              try {
                                await postJson(
                                  `/api/v1/deals/${dealId}/comments`,
                                  { target_type: "METRIC", target_id: selectedMetric.metric_code, body: commentText.trim() },
                                  actorId,
                                  role
                                );
                                setCommentText("");
                                showToast("ok", `Logged reviewer note on ${selectedMetric.metric_code}`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="px-3 py-1.5 rounded-md bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white text-xs font-semibold"
                          >
                            Post
                          </button>
                        </div>
                      )}
                      {metricComments.length > 0 && (
                        <div className="space-y-1.5 max-h-28 overflow-auto">
                          {metricComments.map((cm) => (
                            <div key={cm.comment_id} className={`p-2 rounded-md border text-xs ${cardBg}`}>
                              <div className={`flex items-center justify-between text-[10px] font-mono mb-0.5 ${muted}`}>
                                <span>
                                  <span className="font-bold text-[#6B1D57] dark:text-amber-300">{cm.author_id}</span> ({cm.author_role})
                                </span>
                                <span>{cm.created_at.slice(0, 19).replace("T", " ")} UTC</span>
                              </div>
                              <div>{cm.body}</div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>

              {/* Right Pane: Verified Extraction Card (U-06) + Live PDF.js Canvas */}
              <div className="col-span-7 flex flex-col min-h-0">
                {activeField && (
                  <div className={`px-4 py-2 border-b flex flex-wrap items-center justify-between gap-2 text-xs ${isDark ? "bg-[#111827] border-slate-800" : "bg-amber-50/70 border-amber-200"}`}>
                    <div className="flex items-center gap-2">
                      <CheckCircle2 className="w-4 h-4 text-emerald-500 shrink-0" />
                      <span className="font-semibold">{activeField.field_name.replace(/_/g, " ")}</span>
                      <span className="px-2 py-0.5 rounded bg-[#6B1D57] text-white font-mono font-bold text-[11px]">
                        {activeField.raw_value} {activeField.unit}
                      </span>
                      <span className={`font-mono text-[11px] ${muted}`}>
                        {activeField.detected_type} · p.{activeField.printed_page || activeField.pdf_page} (PDF {activeField.pdf_page})
                      </span>
                    </div>
                    <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-300 font-semibold">
                      Confidence {Math.round((activeField.confidence || 1) * 100)}% · {activeField.basis}
                    </span>
                  </div>
                )}
                <div className="flex-1 min-h-0">
                  <PdfSourceViewer field={activeField} />
                </div>
              </div>
            </div>
          )}

          {/* SCREEN 2: DATA ROOM, PIPELINE RUNNER & LIVE BID/CME SIMULATOR */}
          {screen === 2 && (
            <div className="p-5 max-w-7xl mx-auto w-full space-y-5">
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                <div className={`rounded-xl border p-4 space-y-3 ${cardBg}`}>
                  <div className="flex items-center gap-2 text-sm font-bold">
                    <Upload className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" /> Ingest Filing / Policy / CME
                  </div>
                  <input
                    type="file"
                    disabled={isReadOnly}
                    onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                    className={`w-full text-xs disabled:opacity-40 file:mr-2 file:py-1 file:px-2.5 file:rounded file:border-0 file:bg-[#6B1D57] file:text-white ${muted}`}
                  />
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div>
                      <label className={`block text-[10px] mb-1 ${muted}`}>Document Type</label>
                      <select disabled={isReadOnly} value={uploadType} onChange={(e) => setUploadType(e.target.value)} className={`w-full px-2 py-1.5 rounded-md border ${inputBg}`}>
                        <option value="AUTO">Auto Detect</option>
                        <option value="RHP">RHP</option>
                        <option value="DRHP">DRHP</option>
                        <option value="ANCHOR_LETTER">Anchor Letter</option>
                        <option value="PRICE_BAND_AD">Price Band Ad</option>
                        <option value="CME_SUMMARY">CME / Pillar 3 (CSV/PDF)</option>
                        <option value="RATING_RATIONALE">Rating Rationale</option>
                        <option value="INVESTMENT_POLICY">Investment Policy</option>
                        <option value="PUBLIC_SNAPSHOT">Public Snapshot (CSV)</option>
                        <option value="SAMPLE_NOTE">Sample Note (Ref Only)</option>
                      </select>
                    </div>
                    <div>
                      <label className={`block text-[10px] mb-1 ${muted}`}>Confidentiality</label>
                      <select disabled={isReadOnly} value={uploadConf} onChange={(e) => setUploadConf(e.target.value)} className={`w-full px-2 py-1.5 rounded-md border ${inputBg}`}>
                        <option value="PUBLIC">PUBLIC</option>
                        <option value="INTERNAL">INTERNAL</option>
                        <option value="RESTRICTED" disabled={summary.app_mode === "SANDBOX"}>
                          {summary.app_mode === "SANDBOX" ? "RESTRICTED (Blocked in Sandbox)" : "RESTRICTED"}
                        </option>
                      </select>
                    </div>
                  </div>
                  <div>
                    <label className={`block text-[10px] mb-1 ${muted}`}>Retrieval Timestamp (ISO UTC — optional, for 24h TTL)</label>
                    <input disabled={isReadOnly} value={uploadTs} onChange={(e) => setUploadTs(e.target.value)} placeholder="e.g. 2026-12-10T10:00:00Z" className={`w-full px-2.5 py-1.5 rounded-md border text-xs font-mono ${inputBg}`} />
                  </div>
                  <button
                    disabled={isReadOnly || !uploadFile}
                    onClick={async () => {
                      if (!uploadFile) return;
                      try {
                        const res = await uploadDocument(dealId, uploadFile, uploadType, uploadConf, uploadTs, actorId, role);
                        showToast("ok", `Ingested ${res.file_name} as ${res.detected_type} (${res.extracted_count} fields).`);
                        setUploadFile(null);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="w-full py-2 rounded-md bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white font-semibold text-xs"
                  >
                    Upload &amp; Extract Document
                  </button>
                </div>

                <div className={`rounded-xl border p-4 flex flex-col justify-between space-y-3 ${cardBg}`}>
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2 text-sm font-bold">
                        <Play className="w-4 h-4 text-emerald-500" /> Appraisal Compiler
                      </div>
                      <div className="flex items-center gap-1 text-[11px] font-mono">
                        {(["MAINBOARD", "SME"] as const).map((prof) => (
                          <button
                            key={prof}
                            disabled={isReadOnly}
                            onClick={async () => {
                              if (dealProfile === prof) return;
                              try {
                                await postJson(`/api/v1/deals/${dealId}/profile`, { profile: prof }, actorId, role);
                                showToast("ok", `Switched profile to ${prof}`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className={`px-2 py-0.5 rounded border ${
                              dealProfile === prof ? "bg-[#6B1D57] border-[#6B1D57] text-white" : subBg
                            }`}
                          >
                            {prof}
                          </button>
                        ))}
                      </div>
                    </div>
                    <p className={`text-xs ${muted}`}>
                      Rebuilds the 8-tab Excel model, runs Headless LibreOffice parity verification, evaluates Policy &amp; CME rules,
                      and exports fresh Word &amp; PDF IC Notes with charts.
                    </p>
                    <div className="space-y-1.5 text-xs">
                      <label className="flex items-center gap-2">
                        <input disabled={isReadOnly} type="checkbox" checked={pipelineUseLlm} onChange={(e) => setPipelineUseLlm(e.target.checked)} />
                        Enable local Qwen2.5-7B prose synthesis
                      </label>
                      <label className="flex items-center gap-2">
                        <input disabled={isReadOnly} type="checkbox" checked={pipelineReingest} onChange={(e) => setPipelineReingest(e.target.checked)} />
                        Re-extract PDF source documents before compile
                      </label>
                    </div>
                    {lastPipelineMsg && (
                      <div className="p-2 rounded bg-emerald-500/10 border border-emerald-500/30 text-[11px] font-mono text-emerald-700 dark:text-emerald-300">
                        {lastPipelineMsg}
                      </div>
                    )}
                  </div>
                  <button
                    disabled={isReadOnly || pipelineRunning || summary.documents.length === 0}
                    onClick={async () => {
                      setPipelineRunning(true);
                      setLastPipelineMsg("Compiling workbook, LibreOffice parity & Word/PDF IC Note...");
                      try {
                        const res = await postJson(`/api/v1/deals/${dealId}/run-pipeline`, { use_llm: pipelineUseLlm, reingest_docs: pipelineReingest }, actorId, role);
                        const msg = `Done in ${res.timings.total_sec}s · Parity ${res.parity} · Policy ${res.overall_policy} · ${res.charts.length} charts`;
                        setLastPipelineMsg(msg);
                        showToast("ok", msg);
                        await reload();
                      } catch (e: any) {
                        setLastPipelineMsg("");
                        showToast("err", e.message);
                      } finally {
                        setPipelineRunning(false);
                      }
                    }}
                    className="w-full py-2 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-semibold text-xs flex items-center justify-center gap-1.5"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${pipelineRunning ? "animate-spin" : ""}`} />
                    {pipelineRunning ? "Compiling..." : `Run Full Appraisal Pipeline (${summary.deal.current_version})`}
                  </button>
                </div>

                <div className={`rounded-xl border p-4 flex flex-col justify-between space-y-3 ${cardBg}`}>
                  <div className="space-y-2.5">
                    <div className="flex items-center gap-2 text-sm font-bold">
                      <Sliders className="w-4 h-4 text-[#D97706]" /> Live Bid &amp; RBI SFB CME Simulator
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <label className={`block text-[10px] mb-1 ${muted}`}>Proposed Bid (₹ Cr)</label>
                        <input disabled={isReadOnly} type="number" step="0.5" value={bidCr} onChange={(e) => setBidCr(e.target.value)} className={`w-full px-2.5 py-1.5 rounded-md border font-mono ${inputBg}`} />
                      </div>
                      <div>
                        <label className={`block text-[10px] mb-1 ${muted}`}>Bid Price (blank = Cap)</label>
                        <input disabled={isReadOnly} type="number" value={bidPrice} onChange={(e) => setBidPrice(e.target.value)} placeholder="Cap price" className={`w-full px-2.5 py-1.5 rounded-md border font-mono ${inputBg}`} />
                      </div>
                    </div>
                    <div className="text-xs">
                      <label className={`block text-[10px] mb-1 ${muted}`}>Bidding Route</label>
                      <select disabled={isReadOnly} value={bidRoute} onChange={(e) => setBidRoute(e.target.value as "QIB_NON_ANCHOR" | "ANCHOR")} className={`w-full px-2.5 py-1.5 rounded-md border font-mono ${inputBg}`}>
                        <option value="QIB_NON_ANCHOR">QIB Non-Anchor (No Lock-In)</option>
                        <option value="ANCHOR">Anchor Investor (30d/90d Lock-In)</option>
                      </select>
                    </div>
                    <label className="flex items-center gap-2 text-xs">
                      <input disabled={isReadOnly} type="checkbox" checked={slWaiver} onChange={(e) => setSlWaiver(e.target.checked)} />
                      IC Stop-Loss Waiver logged (for Anchor route)
                    </label>
                  </div>
                  <button
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        const res = await postJson(
                          `/api/v1/deals/${dealId}/simulate-bid`,
                          { proposed_bid_cr: parseFloat(bidCr) || 25, bid_price: bidPrice ? parseFloat(bidPrice) : null, bid_route: bidRoute, stop_loss_waiver: slWaiver },
                          actorId,
                          role
                        );
                        showToast("ok", `Simulated ₹${bidCr} Cr (${bidRoute}) → Policy: ${res.overall_policy}`);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="w-full py-2 rounded-md bg-[#D97706] hover:bg-amber-600 disabled:opacity-40 text-white font-semibold text-xs"
                  >
                    Simulate Bid &amp; Re-Evaluate Limits
                  </button>
                </div>
              </div>

              {/* Source Register */}
              <div className={`rounded-xl border overflow-hidden ${cardBg}`}>
                <div className={`px-4 py-2.5 border-b flex items-center justify-between ${isDark ? "border-slate-800" : "border-slate-200"}`}>
                  <div className="text-xs font-bold uppercase tracking-wider">Ingested Source Register ({summary.documents.length} files)</div>
                  <div className={`text-[11px] font-mono ${muted}`}>As-Of {summary.deal.as_of_date}</div>
                </div>
                <table className="w-full text-xs">
                  <thead className={`font-mono text-[11px] ${subBg} ${muted}`}>
                    <tr>
                      <th className="text-left px-3 py-2">Doc ID</th>
                      <th className="text-left px-3 py-2">File Name</th>
                      <th className="text-left px-3 py-2">Type</th>
                      <th className="text-left px-3 py-2">Filing Date</th>
                      <th className="text-left px-3 py-2">Primary</th>
                      <th className="text-left px-3 py-2">License</th>
                      <th className="text-left px-3 py-2">Freshness</th>
                      <th className="text-left px-3 py-2">SHA-256</th>
                    </tr>
                  </thead>
                  <tbody className={`divide-y font-mono ${isDark ? "divide-slate-800/70" : "divide-slate-100"}`}>
                    {summary.documents.map((d) => (
                      <tr key={d.doc_id}>
                        <td className="px-3 py-2 font-semibold text-[#6B1D57] dark:text-amber-300">{d.doc_id}</td>
                        <td className={`px-3 py-2 font-sans ${d.redacted ? "text-rose-500 italic" : ""}`}>{d.file_name}</td>
                        <td className="px-3 py-2"><span className={`px-1.5 py-0.5 rounded border ${subBg}`}>{d.detected_type}</span></td>
                        <td className="px-3 py-2">{d.filing_date}</td>
                        <td className="px-3 py-2">{d.primary_evidence_allowed ? <span className="text-emerald-600 dark:text-emerald-400">YES</span> : <span className="text-rose-500">REF ONLY</span>}</td>
                        <td className={`px-3 py-2 ${muted}`}>{d.confidentiality} / {d.license_flag || "STD"}</td>
                        <td className="px-3 py-2">{d.stale_24h ? <span className="text-rose-500 font-bold">STALE</span> : <span className="text-emerald-600 dark:text-emerald-400">FRESH</span>}</td>
                        <td className={`px-3 py-2 ${muted}`}>{String(d.sha256_checksum || "").slice(0, 12)}…</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* SCREEN 3: OCR & DUAL-PARSER VERIFICATION QUEUE */}
          {screen === 3 && (
            <div className="p-5 max-w-6xl mx-auto w-full space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-bold">OCR &amp; Dual-Parser Verification Queue</h2>
                  <p className={`text-xs ${muted}`}>Confirm or correct scanned Policy clauses and low-confidence table rows visually against cropped PDF snippets.</p>
                </div>
                <span className="text-xs font-mono font-semibold">{summary.ocr_items.length} item(s)</span>
              </div>

              {summary.ocr_items.map((it) => (
                <div key={it.item_id} className={`rounded-xl border p-4 grid grid-cols-12 gap-4 ${cardBg}`}>
                  <div className="col-span-7 space-y-2">
                    <div className="flex items-center justify-between text-xs font-mono">
                      <span className="font-bold text-[#6B1D57] dark:text-amber-300">{it.clause_anchor}</span>
                      <span className={muted}>{it.source_file} (p.{it.pdf_page})</span>
                    </div>
                    <div className="bg-white rounded-lg p-2 border border-slate-200">
                      <img src={`${API_BASE}/api/v1/crops/${it.crop_png_path}`} alt={it.clause_anchor} className="max-h-40 object-contain mx-auto" />
                    </div>
                    <div className={`text-xs font-mono p-2 rounded border ${subBg}`}>{it.extracted_text}</div>
                  </div>
                  <div className="col-span-5 flex flex-col justify-between space-y-2 text-xs font-mono">
                    <div className={`p-3 rounded-lg border space-y-1 ${subBg}`}>
                      <div>OCR: <b>{it.s_ocr}</b> · Agree: <b>{it.s_agree}</b> · Conf: <b className="text-rose-500">{it.confidence}</b></div>
                      <div>Status: <b className={it.validation_status === "HUMAN_VERIFIED" ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-300"}>{it.validation_status}</b></div>
                    </div>
                    <div>
                      <label className={`block text-[10px] font-sans mb-1 ${muted}`}>Confirmed / Corrected Value</label>
                      <input disabled={isReadOnly} value={ocrValues[it.item_id] ?? it.extracted_value} onChange={(e) => setOcrValues({ ...ocrValues, [it.item_id]: e.target.value })} className={`w-full px-2.5 py-1.5 rounded-md border ${inputBg}`} />
                    </div>
                    <input disabled={isReadOnly} value={ocrReasons[it.item_id] ?? "Verified visually against cropped PDF snippet"} onChange={(e) => setOcrReasons({ ...ocrReasons, [it.item_id]: e.target.value })} className={`px-2.5 py-1.5 rounded-md border font-sans ${inputBg}`} />
                    <div className="flex gap-2">
                      <button
                        disabled={isReadOnly}
                        onClick={async () => {
                          try {
                            const val = ocrValues[it.item_id] ?? it.extracted_value;
                            await postJson(`/api/v1/ocr/${it.item_id}/verify`, { confirmed_value: val, clause_anchor: it.clause_anchor, reason: ocrReasons[it.item_id] || "Verified", action: "CONFIRM" }, actorId, role);
                            showToast("ok", `Confirmed ${it.item_id} (${val})`);
                            await reload();
                          } catch (e: any) {
                            showToast("err", e.message);
                          }
                        }}
                        className="flex-1 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-semibold"
                      >
                        Confirm
                      </button>
                      <button
                        disabled={isReadOnly}
                        onClick={async () => {
                          try {
                            const val = ocrValues[it.item_id] ?? it.extracted_value;
                            await postJson(`/api/v1/ocr/${it.item_id}/verify`, { confirmed_value: val, clause_anchor: it.clause_anchor, reason: ocrReasons[it.item_id] || "Corrected", action: "REJECT" }, actorId, role);
                            showToast("ok", `Overrode ${it.item_id} → ${val}`);
                            await reload();
                          } catch (e: any) {
                            showToast("err", e.message);
                          }
                        }}
                        className="flex-1 py-1.5 rounded-md bg-[#D97706] hover:bg-amber-600 disabled:opacity-40 text-white font-semibold"
                      >
                        Override
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* SCREEN 4: POLICY COMPLIANCE, VERSION DIFF, EXCEPTIONS & 4-EYES */}
          {screen === 4 && (
            <div className="p-5 max-w-7xl mx-auto w-full space-y-5">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className={`rounded-xl border p-4 space-y-2.5 ${cardBg}`}>
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-bold">
                      <RefreshCw className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" /> Additive Recompilation
                    </div>
                    <span className="text-xs font-mono font-semibold">Current: {summary.deal.current_version}</span>
                  </div>
                  <input disabled={isReadOnly} value={regenReason} onChange={(e) => setRegenReason(e.target.value)} className={`w-full px-3 py-1.5 rounded-md border text-xs ${inputBg}`} />
                  <button
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        const res = await postJson(`/api/v1/deals/${dealId}/regenerate`, { reason: regenReason, use_llm: false }, actorId, role);
                        showToast("ok", `Recompiled ${res.previous_version} → ${res.new_version} · Parity ${res.parity}`);
                        setDiffResult(res.diff);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="w-full py-2 rounded-md bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white font-semibold text-xs"
                  >
                    Regenerate Additive Version (Preserves {summary.deal.current_version} Immutable)
                  </button>
                </div>

                <div className={`rounded-xl border p-4 space-y-2.5 ${cardBg}`}>
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2 text-sm font-bold">
                      <Lock className="w-4 h-4 text-emerald-500" /> 4-Eyes Checker Approval Gate
                    </div>
                    <span className="text-xs font-mono font-semibold text-emerald-600 dark:text-emerald-400">{summary.deal.approval_status}</span>
                  </div>
                  <div className={`text-[11px] font-mono ${muted}`}>
                    Maker: <b>{summary.deal.maker_id || "NONE"}</b> · Active Actor: <b>{actorId} ({role})</b>
                  </div>
                  <input disabled={isReadOnly} value={approveNote} onChange={(e) => setApproveNote(e.target.value)} className={`w-full px-3 py-1.5 rounded-md border text-xs ${inputBg}`} />
                  <button
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        const res = await postJson(`/api/v1/deals/${dealId}/approve`, { approval_note: approveNote }, actorId, role);
                        showToast("ok", `4-Eyes Approved by ${res.checker_id} on ${res.version}`);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="w-full py-2 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-semibold text-xs"
                  >
                    Checker Sign-Off &amp; Lock Version
                  </button>
                </div>
              </div>

              {/* Policy Table */}
              <div className={`rounded-xl border overflow-hidden ${cardBg}`}>
                <div className={`px-4 py-2.5 border-b flex items-center justify-between ${isDark ? "border-slate-800" : "border-slate-200"}`}>
                  <span className="text-xs font-bold uppercase tracking-wider flex items-center gap-2">
                    <ShieldCheck className="w-4 h-4 text-emerald-500" /> Policy-as-Code &amp; RBI SFB CME Evaluation ({dealProfile})
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                    <span className={muted}>Bid ₹{summary.deal.proposed_bid_cr || "25.00"} Cr · {summary.deal.bid_route || "QIB_NON_ANCHOR"}</span>
                    <div className="flex items-center gap-1 text-[10.5px]">
                      {(
                        [
                          { id: "AU_SFB", label: "AU SFB" },
                          { id: "AU_UNIVERSAL_TRANSITION", label: "Universal Bank Transition" },
                        ] as const
                      ).map((bm) => {
                        const activeBm = (summary.deal.bank_mode || "AU_SFB") === bm.id;
                        return (
                          <button
                            key={bm.id}
                            disabled={isReadOnly}
                            onClick={async () => {
                              if (activeBm) return;
                              try {
                                await postJson(`/api/v1/deals/${dealId}/bank-mode`, { bank_mode: bm.id }, actorId, role);
                                showToast("ok", `Switched RBI CME governance mode to ${bm.label}`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className={`px-2 py-0.5 rounded border disabled:opacity-50 ${
                              activeBm ? "bg-[#6B1D57] border-[#6B1D57] text-white font-semibold" : subBg
                            }`}
                          >
                            {bm.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
                <table className="w-full text-xs">
                  <thead className={`font-mono text-[11px] ${subBg} ${muted}`}>
                    <tr>
                      <th className="text-left px-3 py-2">Rule</th>
                      <th className="text-left px-3 py-2">Clause</th>
                      <th className="text-left px-3 py-2">Threshold</th>
                      <th className="text-left px-3 py-2">Actual</th>
                      <th className="text-left px-3 py-2">Headroom</th>
                      <th className="text-left px-3 py-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className={`divide-y font-mono ${isDark ? "divide-slate-800/70" : "divide-slate-100"}`}>
                    {summary.compliance.map((c) => (
                      <tr key={c.test_id}>
                        <td className="px-3 py-2 font-sans font-semibold">{c.rule_name}</td>
                        <td className={`px-3 py-2 ${muted}`}>{c.policy_clause}</td>
                        <td className="px-3 py-2">{c.threshold_expr}</td>
                        <td className={`px-3 py-2 ${String(c.actual_value).includes("REDACTED") ? "text-[#6B1D57] dark:text-indigo-300 italic" : ""}`}>{c.actual_value}</td>
                        <td className="px-3 py-2">{c.headroom_value}</td>
                        <td className="px-3 py-2">
                          <span className={`px-2 py-0.5 rounded text-[10px] font-bold ${String(c.status).startsWith("PASS") ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : c.status === "FAIL" || c.status === "BLOCKED" ? "bg-rose-500/15 text-rose-700 dark:text-rose-300" : "bg-amber-500/15 text-amber-700 dark:text-amber-300"}`}>
                            {c.status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Version History & Diff */}
              <div className={`rounded-xl border p-4 space-y-3 ${cardBg}`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs font-bold uppercase tracking-wider flex items-center gap-2">
                    <GitCompare className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" /> Version History &amp; Diff ({versionList.length})
                  </div>
                  <div className="flex items-center gap-2 text-xs font-mono">
                    <select value={diffFromVer} onChange={(e) => setDiffFromVer(e.target.value)} className={`px-2 py-1 rounded border ${inputBg}`}>
                      {versionList.map((v) => <option key={v.version} value={v.version}>From {v.version}</option>)}
                      {versionList.length === 0 && <option value="v1.0">From v1.0</option>}
                    </select>
                    <span>→</span>
                    <select value={diffToVer} onChange={(e) => setDiffToVer(e.target.value)} className={`px-2 py-1 rounded border ${inputBg}`}>
                      {versionList.map((v) => <option key={v.version} value={v.version}>To {v.version}</option>)}
                      {versionList.length === 0 && <option value="v1.0">To v1.0</option>}
                    </select>
                    <button
                      onClick={async () => {
                        try {
                          setDiffResult(await fetchVersionDiff(dealId, diffFromVer, diffToVer));
                        } catch (e: any) {
                          showToast("err", e.message);
                        }
                      }}
                      className="px-3 py-1 rounded bg-[#6B1D57] text-white font-semibold"
                    >
                      Compare
                    </button>
                  </div>
                </div>
                {versionList.length > 0 && (
                  <table className="w-full text-xs font-mono">
                    <thead className={`text-[11px] ${subBg} ${muted}`}>
                      <tr>
                        <th className="text-left px-3 py-1.5">Version</th>
                        <th className="text-left px-3 py-1.5">Actor</th>
                        <th className="text-left px-3 py-1.5">Parity</th>
                        <th className="text-left px-3 py-1.5">Policy</th>
                        <th className="text-left px-3 py-1.5">Downloads</th>
                      </tr>
                    </thead>
                    <tbody className={`divide-y ${isDark ? "divide-slate-800/70" : "divide-slate-100"}`}>
                      {versionList.map((v) => (
                        <tr key={v.version_pk}>
                          <td className="px-3 py-2 font-bold text-[#6B1D57] dark:text-amber-300">{v.version}</td>
                          <td className="px-3 py-2">{v.created_by}</td>
                          <td className="px-3 py-2 text-emerald-600 dark:text-emerald-400">{v.parity_summary}</td>
                          <td className="px-3 py-2">{v.overall_policy}</td>
                          <td className="px-3 py-2 space-x-2 text-[11px]">
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/excel?version=${v.version}`} className="underline">Excel</a>
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note_pdf?version=${v.version}`} className="underline">PDF</a>
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/exceptions?version=${v.version}`} className="underline">Exceptions</a>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {diffResult && (
                  <div className={`p-3 rounded-lg border text-xs font-mono space-y-1 ${subBg}`}>
                    <div className="font-bold">
                      Diff ({diffResult.from_version} → {diffResult.to_version}): {diffResult.metrics_changed.length} metric · {diffResult.exceptions_changed.length} exception delta(s)
                    </div>
                    {diffResult.metrics_changed.map((mc) => (
                      <div key={mc.metric_code}>
                        <b>{mc.metric_name}</b>: <span className="line-through text-rose-500">{mc.before ?? "NONE"}</span> → <span className="text-emerald-600 dark:text-emerald-400 font-bold">{mc.after ?? "NONE"}</span>
                      </div>
                    ))}
                    {diffResult.exceptions_changed.map((ec) => (
                      <div key={ec.base_id}>
                        <b>{ec.base_id}</b> [{ec.change}]: {ec.before ?? "NONE"} → {ec.after ?? "CLEARED"}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Exceptions */}
              <div className={`rounded-xl border p-4 space-y-3 ${cardBg}`}>
                <div className="text-xs font-bold uppercase tracking-wider flex items-center gap-2">
                  <ShieldAlert className="w-4 h-4 text-rose-500" /> Exceptions &amp; Conflict Arbitrator ({summary.exceptions.length})
                </div>
                <div className="space-y-2.5">
                  {summary.exceptions.map((ex) => (
                    <div key={ex.exception_id} className={`p-3 rounded-lg border space-y-2 ${subBg}`}>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                        <div className="flex items-center gap-2">
                          <span className="font-bold">{ex.category.replace(/_/g, " ")}</span>
                          <span className={`px-1.5 py-0.5 rounded font-bold text-[10px] ${ex.severity === "BLOCKER" ? "bg-rose-500/15 text-rose-600 dark:text-rose-300" : ex.severity === "HIGH" ? "bg-amber-500/15 text-amber-700 dark:text-amber-300" : "bg-slate-500/15"}`}>
                            {ex.severity}
                          </span>
                        </div>
                        <span className={`font-bold ${ex.adjudication_status === "OPEN" ? "text-rose-500" : "text-emerald-600 dark:text-emerald-400"}`}>
                          {ex.adjudication_status}
                        </span>
                      </div>
                      <div className="text-xs">{ex.detected_condition}</div>
                      {ex.adjudication_status === "OPEN" && !isReadOnly && (
                        <div className="space-y-2 pt-1">
                          <input value={exReason[ex.exception_id] ?? "Adjudicated per Tier-1 source hierarchy"} onChange={(e) => setExReason({ ...exReason, [ex.exception_id]: e.target.value })} className={`w-full px-2.5 py-1.5 rounded-md border text-xs ${inputBg}`} />
                          <div className="flex flex-wrap gap-2">
                            {(ex.competing_values && ex.competing_values.length > 0 ? ex.competing_values : [{ rank: 1, source: "Reviewer Acknowledgement", value: "ACKNOWLEDGED" }]).map((cv: any, i: number) => (
                              <button
                                key={i}
                                onClick={async () => {
                                  try {
                                    await postJson(`/api/v1/exceptions/${ex.exception_id}/resolve`, { selected_value: String(cv.value), selected_source: String(cv.source), rationale: exReason[ex.exception_id] || "Adjudicated" }, actorId, role);
                                    showToast("ok", `Resolved ${ex.exception_id} → ${cv.value}`);
                                    await reload();
                                  } catch (e: any) {
                                    showToast("err", e.message);
                                  }
                                }}
                                className="px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-mono"
                              >
                                Select [R{cv.rank}]: {cv.value}
                              </button>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Tamper-Evident Audit Chain */}
              <div className={`rounded-xl border p-4 space-y-2 ${cardBg}`}>
                <div className="flex items-center justify-between text-xs font-mono">
                  <span className="font-bold flex items-center gap-1.5">
                    <FileCheck className="w-4 h-4 text-emerald-500" /> Append-Only SHA-256 Audit Chain (Latest 12)
                  </span>
                  <span className="text-emerald-600 dark:text-emerald-400">Head: {summary.audit_chain.head_hash?.slice(0, 18)}…</span>
                </div>
                <div className={`max-h-48 overflow-auto divide-y text-[11px] font-mono ${isDark ? "divide-slate-800/60" : "divide-slate-100"}`}>
                  {summary.audit_events.slice(0, 12).map((ev) => (
                    <div key={ev.event_id} className="py-1.5 flex items-center justify-between gap-3">
                      <div className="truncate">
                        <span className={muted}>#{ev.seq_no}</span>{" "}
                        <span className="font-semibold text-[#6B1D57] dark:text-amber-300">{ev.action}</span>{" "}
                        <span>[{ev.actor_id} · {ev.version}]</span>{" "}
                        <span className={muted}>{ev.target_ref} → {ev.after_value}</span>
                      </div>
                      <span className={`shrink-0 ${muted}`}>{ev.event_hash.slice(0, 10)}…</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* SCREEN 5: IN-APP 10-SECTION IC NOTE PREVIEW */}
          {screen === 5 && (
            <div className="p-5 max-w-5xl mx-auto w-full space-y-4">
              <div className={`rounded-xl border p-4 flex flex-wrap items-center justify-between gap-3 ${cardBg}`}>
                <div>
                  <div className="flex items-center gap-2 text-base font-bold">
                    <BookOpen className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" />
                    IC Appraisal Note — {summary.deal.issuer_name} ({summary.deal.current_version})
                  </div>
                  <div className={`text-xs font-mono mt-0.5 ${muted}`}>
                    {dealProfile} · Policy Gate: {summary.deal.overall_policy_status} · Section Sign-Offs: {approvedSections}/9
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <a href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note_pdf`} className="px-3 py-1.5 rounded-md bg-[#6B1D57] hover:bg-[#581647] text-white text-xs font-semibold flex items-center gap-1">
                    <Download className="w-3.5 h-3.5" /> Download PDF
                  </a>
                  <a href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note`} className={`px-3 py-1.5 rounded-md border text-xs font-semibold flex items-center gap-1 ${inputBg}`}>
                    <Download className="w-3.5 h-3.5" /> Word (.docx)
                  </a>
                </div>
              </div>

              {icSections.map((sec) => {
                const isBlankSec10 = sec.section_number === 10;
                return (
                  <div key={sec.section_id} className={`rounded-xl border p-4 space-y-2.5 ${cardBg}`}>
                    <div className={`flex flex-wrap items-center justify-between gap-2 border-b pb-2 ${isDark ? "border-slate-800" : "border-slate-100"}`}>
                      <div className="text-sm font-bold">{sec.section_number}. {sec.section_name}</div>
                      <div className="flex items-center gap-2">
                        <span className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${sec.reviewer_status === "APPROVED" ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : sec.reviewer_status === "NEEDS_REVISION" ? "bg-rose-500/15 text-rose-700 dark:text-rose-300" : subBg}`}>
                          {sec.reviewer_status}
                        </span>
                        {!isBlankSec10 && !isReadOnly && (
                          <>
                            <button
                              onClick={async () => {
                                try {
                                  await postJson(`/api/v1/deals/${dealId}/ic-sections/${sec.section_id}/review`, { reviewer_status: "APPROVED" }, actorId, role);
                                  showToast("ok", `Section ${sec.section_number} approved`);
                                  await reload();
                                } catch (e: any) {
                                  showToast("err", e.message);
                                }
                              }}
                              className="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold"
                            >
                              Approve
                            </button>
                            <button
                              onClick={async () => {
                                try {
                                  await postJson(`/api/v1/deals/${dealId}/ic-sections/${sec.section_id}/review`, { reviewer_status: "NEEDS_REVISION" }, actorId, role);
                                  showToast("ok", `Section ${sec.section_number} flagged for revision`);
                                  await reload();
                                } catch (e: any) {
                                  showToast("err", e.message);
                                }
                              }}
                              className="px-2 py-1 rounded bg-[#D97706] hover:bg-amber-600 text-white text-[11px] font-semibold"
                            >
                              Flag Revision
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    {isBlankSec10 ? (
                      <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/40 text-xs font-mono space-y-1">
                        <div className="font-bold flex items-center gap-1.5 text-amber-700 dark:text-amber-300">
                          <AlertTriangle className="w-4 h-4" /> ZERO AUTO-DECISIONS GOVERNANCE GUARD
                        </div>
                        <div className={muted}>
                          Final Committee View (Bid / Do Not Bid / Defer), Approved Bid Size, Route, and 4-Eyes Sign-Off remain strictly BLANK for AU Bankers.
                        </div>
                      </div>
                    ) : (
                      <div className="space-y-2 text-xs leading-relaxed">
                        {sec.verified_facts.map((vf, idx) => (
                          <div key={`e-${idx}`} className="flex items-start gap-2">
                            <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-700 dark:text-sky-300 font-mono text-[10px] font-bold shrink-0">EXT</span>
                            <span>{vf.replace(/^\[EXT[^\]]*\]\s*/, "")}</span>
                          </div>
                        ))}
                        {sec.calculated_facts.map((cf, idx) => (
                          <div key={`c-${idx}`} className="flex items-start gap-2">
                            <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 font-mono text-[10px] font-bold shrink-0">CALC</span>
                            <span>{cf.replace(/^\[CALC[^\]]*\]\s*/, "")}</span>
                          </div>
                        ))}
                        {sec.narrative_ai_synth && (
                          <div className="p-2.5 rounded-lg bg-[#6B1D57]/8 border border-[#6B1D57]/25 flex items-start gap-2">
                            <span className="px-1.5 py-0.5 rounded bg-[#6B1D57] text-white font-mono text-[10px] font-bold shrink-0">SYNTH</span>
                            <span className="italic">{sec.narrative_ai_synth}</span>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </main>
      </div>

      {/* + NEW DEAL MODAL */}
      {showNewDeal && !isReadOnly && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className={`rounded-xl border p-5 w-full max-w-md space-y-3 ${cardBg}`}>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-bold">
                <FileText className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" /> Create New IPO Appraisal Deal
              </div>
              <button onClick={() => setShowNewDeal(false)}><X className="w-4 h-4" /></button>
            </div>
            <div className="space-y-2.5 text-xs">
              <div>
                <label className={`block text-[10px] mb-1 ${muted}`}>Deal ID</label>
                <input value={newDealId} onChange={(e) => setNewDealId(e.target.value)} placeholder="e.g. ACME-DEFENCE-2026" className={`w-full px-3 py-1.5 rounded-md border font-mono ${inputBg}`} />
              </div>
              <div>
                <label className={`block text-[10px] mb-1 ${muted}`}>Issuer Legal Name</label>
                <input value={newIssuer} onChange={(e) => setNewIssuer(e.target.value)} placeholder="e.g. Acme Defence Systems Ltd." className={`w-full px-3 py-1.5 rounded-md border ${inputBg}`} />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className={`block text-[10px] mb-1 ${muted}`}>As-Of Date</label>
                  <input type="date" value={newAsOf} onChange={(e) => setNewAsOf(e.target.value)} className={`w-full px-3 py-1.5 rounded-md border font-mono ${inputBg}`} />
                </div>
                <div>
                  <label className={`block text-[10px] mb-1 ${muted}`}>IPO Profile</label>
                  <select value={newProfile} onChange={(e) => setNewProfile(e.target.value as "MAINBOARD" | "SME")} className={`w-full px-3 py-1.5 rounded-md border font-mono ${inputBg}`}>
                    <option value="MAINBOARD">MAINBOARD</option>
                    <option value="SME">SME (SEBI Reg 261)</option>
                  </select>
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setShowNewDeal(false)} className={`px-3 py-1.5 rounded-md border text-xs ${inputBg}`}>Cancel</button>
              <button
                disabled={!newDealId.trim() || !newIssuer.trim()}
                onClick={async () => {
                  try {
                    const res = await postJson("/api/v1/deals", { deal_id: newDealId.trim(), issuer_name: newIssuer.trim(), as_of_date: newAsOf, profile: newProfile }, actorId, role);
                    setShowNewDeal(false);
                    setNewDealId("");
                    setNewIssuer("");
                    await reloadDealsList();
                    setDealId(res.deal.deal_id);
                    setScreen(2);
                    showToast("ok", `Created ${res.deal.deal_id} (${newProfile}). Upload RHP in Data Room.`);
                  } catch (e: any) {
                    showToast("err", e.message);
                  }
                }}
                className="px-4 py-1.5 rounded-md bg-[#6B1D57] hover:bg-[#581647] disabled:opacity-40 text-white font-semibold text-xs"
              >
                Create Deal
              </button>
            </div>
          </div>
        </div>
      )}

      <RhpCopilotDrawer
        open={copilotOpen}
        dealId={dealId}
        issuerName={summary.deal.issuer_name}
        actorRole={role}
        appMode={summary.app_mode}
        isDark={isDark}
        onClose={() => setCopilotOpen(false)}
        onJumpToCitation={(cit: CopilotCitation) => {
          setActiveField({
            field_id: `CIT-${cit.doc_id}-${cit.pdf_page}`,
            field_name: "COPILOT_CITATION",
            raw_value: `p.${cit.printed_page}`,
            unit: cit.detected_type,
            period: "CITED_EXCERPT",
            period_date: summary.deal.as_of_date,
            basis: "VERIFIED_CITATION",
            source_doc_id: cit.doc_id,
            file_name: cit.file_name,
            detected_type: cit.detected_type,
            printed_page: cit.printed_page,
            pdf_page: cit.pdf_page,
            confidence: 1.0,
            bbox: cit.bbox,
          });
          setScreen(1);
          setCopilotOpen(false);
        }}
      />
    </div>
  );
}
