import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Command,
  Compass,
  Database,
  Download,
  Edit3,
  Eye,
  FileCheck,
  FileSpreadsheet,
  FileText,
  GitCompare,
  KeyRound,
  LayoutDashboard,
  Lock,
  MessageSquare,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ScanLine,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  API_BASE,
  downloadAuthenticatedArtifact,
  fetchDeals,
  fetchEvidenceGraph,
  fetchSummary,
  fetchVersionDiff,
  getAccessToken,
  loginAsPersona,
  postJson,
  updateDealLifecycle,
  uploadDocument,
  type ActorRole,
  type CopilotCitation,
  type DealListItem,
  type DealSummary,
  type EvidenceGraphResponse,
  type LineageField,
  type MetricItem,
  type VersionDiffResponse,
} from "./api";
import { BootLoader } from "./components/BootLoader";
import { CommandPalette } from "./components/CommandPalette";
import { DealOverview } from "./components/DealOverview";
import { AuTreasuryPanel } from "./components/AuTreasuryPanel";
import { AuPolicyMatrixPanel } from "./components/AuPolicyMatrixPanel";
import { JudgeTourBar } from "./components/JudgeTourBar";
import { PdfSourceViewer } from "./components/PdfSourceViewer";
import { AuthCropImage } from "./components/AuthCropImage";
import { RhpCopilotDrawer } from "./components/RhpCopilotDrawer";

type ScreenId = 0 | 1 | 2 | 3 | 4 | 5;
type Screen1Tab = "METRICS" | "FIELDS";
type Screen4Tab = "POLICY" | "CONFLICTS" | "FOUR_EYES" | "AUDIT";

const FRIENDLY_STATUS: Record<string, { label: string; tone: "ok" | "warn" | "err" }> = {
  OK: { label: "Verified", tone: "ok" },
  NEG_DENOM_NM: { label: "Masked (NM)", tone: "warn" },
  MISSING_INPUT: { label: "Missing Critical", tone: "err" },
  PERIOD_MISMATCH_BLOCKED: { label: "Period Guard", tone: "ok" },
  BASIS_MISMATCH_BLOCKED: { label: "Basis Guard", tone: "ok" },
  DISCLOSURE_DATE_LAG: { label: "Stale / Refresh", tone: "warn" },
  CURRENT: { label: "Current", tone: "ok" },
};

export default function App() {
  const [deals, setDeals] = useState<DealListItem[]>([]);
  const [dealId, setDealId] = useState<string>("TONBO-2026");
  const [summary, setSummary] = useState<DealSummary | null>(null);
  const [screen, setScreen] = useState<ScreenId>(0);
  const [exportOpen, setExportOpen] = useState<boolean>(false);
  const [copilotOpen, setCopilotOpen] = useState<boolean>(false);
  const [paletteOpen, setPaletteOpen] = useState<boolean>(false);
  const [showTour, setShowTour] = useState<boolean>(false);

  // Boot Console wake state
  const [backendReady, setBackendReady] = useState<boolean>(false);
  const [wakeElapsedSec, setWakeElapsedSec] = useState<number>(0);
  const [wakeProbeCount, setWakeProbeCount] = useState<number>(0);
  const [wakeTimedOut, setWakeTimedOut] = useState<boolean>(false);
  const [wakeAttempt, setWakeAttempt] = useState<number>(0);

  const [role, setRole] = useState<ActorRole>("MAKER");
  const [actorId, setActorId] = useState("maker_dcm_01");
  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);

  // Screen 1: 3-Zone Financials + Extracted Field Registry state
  const [s1Tab, setS1Tab] = useState<Screen1Tab>("METRICS");
  const [s1Search, setS1Search] = useState("");
  const [s1Filter, setS1Filter] = useState<"ALL" | "VERIFIED" | "GUARDED" | "FLAGGED">("ALL");
  const [selectedMetric, setSelectedMetric] = useState<MetricItem | null>(null);
  const [activeField, setActiveField] = useState<LineageField | null>(null);
  const [commentText, setCommentText] = useState("");
  const [overrideTarget, setOverrideTarget] = useState<LineageField | null>(null);
  const [overrideVal, setOverrideVal] = useState("");
  const [overrideReason, setOverrideReason] = useState("");

  // Screen 2: Drag-and-Drop Data Room & Bid Simulator state
  const [dragActive, setDragActive] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadType, setUploadType] = useState("AUTO");
  const [uploadOwner, setUploadOwner] = useState("SEBI / BRLM");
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

  // Screen 3: OCR Zoom Studio state
  const [ocrZoom, setOcrZoom] = useState<number>(1);
  const [ocrValues, setOcrValues] = useState<Record<string, string>>({});
  const [ocrReasons, setOcrReasons] = useState<Record<string, string>>({});
  const [ocrCropFailed, setOcrCropFailed] = useState<Record<string, boolean>>({});

  // Screen 4: Tabbed Governance Vault state
  const [s4Tab, setS4Tab] = useState<Screen4Tab>("POLICY");
  const [exReason, setExReason] = useState<Record<string, string>>({});
  const [regenReason, setRegenReason] = useState("Applied reviewer overrides and recompiled verified workbook & IC Note");
  const [approveNote, setApproveNote] = useState("4-Eyes Checker verification complete; all parity and audit gates confirmed.");
  const [diffFromVer, setDiffFromVer] = useState("v1.0");
  const [diffToVer, setDiffToVer] = useState("v1.0");
  const [diffResult, setDiffResult] = useState<VersionDiffResponse | null>(null);

  // Screen 5: Editorial IC Note outline jump
  const [activeSecNum, setActiveSecNum] = useState<number>(1);
  const [evidenceGraph, setEvidenceGraph] = useState<EvidenceGraphResponse | null>(null);
  const [evidenceLoading, setEvidenceLoading] = useState(false);

  const openEvidenceTrace = async (nodeId: string) => {
    setEvidenceLoading(true);
    try {
      const g = await fetchEvidenceGraph(dealId, nodeId, summary?.deal.current_version);
      setEvidenceGraph(g);
    } catch (e: any) {
      showToast("err", e.message || "Failed to load evidence graph");
    } finally {
      setEvidenceLoading(false);
    }
  };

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
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setBackendReady(false);
    setWakeTimedOut(false);
    setWakeElapsedSec(0);
    setWakeProbeCount(0);

    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      if (!cancelled) {
        const sec = Math.floor((Date.now() - startedAt) / 1000);
        setWakeElapsedSec(sec);
        if (sec >= 95) setWakeTimedOut(true);
      }
    }, 1000);

    const pollHealth = async () => {
      let attempt = 0;
      while (!cancelled) {
        if ((Date.now() - startedAt) / 1000 >= 95) {
          if (!cancelled) setWakeTimedOut(true);
          break;
        }
        attempt += 1;
        if (!cancelled) setWakeProbeCount(attempt);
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
          // Container still waking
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
    setOverrideTarget(null);

    if (!backendReady) return;

    (async () => {
      try {
        if (!getAccessToken()) {
          const user = await loginAsPersona(role);
          setActorId(user.actor_id);
        }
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
      setS1Tab("METRICS");
      setSelectedMetric(target);
      setActiveField(target.lineage_fields[0] || null);
      setOverrideTarget(null);
      setScreen(1);
    }
  };

  // Deduplicated Extracted Field Registry across all lineage fields + any top-level extracted_fields
  const allExtractedFields = useMemo(() => {
    if (!summary) return [];
    const seen = new Map<string, LineageField & { criticality: "CRITICAL" | "NON-CRITICAL"; status: string }>();
    for (const m of summary.metrics) {
      for (const lf of m.lineage_fields) {
        const k = `${lf.field_name}:${lf.period}`;
        if (!seen.has(k)) {
          seen.set(k, { ...lf, criticality: "CRITICAL", status: "VERIFIED" });
        }
      }
    }
    const extra = ((summary as any).extracted_fields || []) as any[];
    for (const ef of extra) {
      const k = `${ef.field_name}:${ef.period}`;
      if (!seen.has(k)) {
        seen.set(k, {
          field_id: ef.field_id || k,
          field_name: ef.field_name,
          raw_value: ef.raw_value || "MISSING",
          unit: ef.unit || "",
          period: ef.period || "",
          period_date: ef.period_date || "",
          basis: ef.basis || "CONSOLIDATED",
          source_doc_id: ef.source_doc_id || "",
          file_name: ef.file_name || "",
          detected_type: ef.detected_type || "RHP",
          printed_page: ef.printed_page || "",
          pdf_page: ef.pdf_page || 1,
          confidence: ef.confidence ?? 0.98,
          bbox: ef.bbox || null,
          criticality: ef.criticality === "NON-CRITICAL" ? "NON-CRITICAL" : "CRITICAL",
          status: ef.validation_status || (ef.raw_value ? "VERIFIED" : "MISSING"),
        });
      }
    }
    // Also surface any metric with MISSING_INPUT as a critical missing record
    for (const m of summary.metrics) {
      if (m.exception_status === "MISSING_INPUT") {
        seen.set(`MISS:${m.metric_code}`, {
          field_id: `MISS-${m.metric_code}`,
          field_name: m.metric_name,
          raw_value: "MISSING (NOT FABRICATED)",
          unit: "N/A",
          period: "REQUIRED",
          period_date: summary.deal.as_of_date,
          basis: "FAIL_CLOSED",
          source_doc_id: "",
          file_name: "Pending Source Document",
          detected_type: "MISSING",
          printed_page: "—",
          pdf_page: 1,
          confidence: 0,
          bbox: null,
          criticality: "CRITICAL",
          status: "MISSING_CRITICAL",
        });
      }
    }
    return Array.from(seen.values());
  }, [summary]);

  const filteredMetrics = useMemo(() => {
    if (!summary) return [];
    const q = s1Search.trim().toLowerCase();
    return summary.metrics.filter((m) => {
      if (s1Filter === "VERIFIED" && m.exception_status !== "OK" && m.exception_status !== "CURRENT") return false;
      if (s1Filter === "GUARDED" && !m.exception_status.includes("BLOCKED") && m.exception_status !== "NEG_DENOM_NM") return false;
      if (s1Filter === "FLAGGED" && m.exception_status !== "MISSING_INPUT" && m.exception_status !== "DISCLOSURE_DATE_LAG") return false;
      if (!q) return true;
      return (
        m.metric_name.toLowerCase().includes(q) ||
        m.metric_code.toLowerCase().includes(q) ||
        m.lineage_note.toLowerCase().includes(q)
      );
    });
  }, [summary, s1Search, s1Filter]);

  const filteredFields = useMemo(() => {
    const q = s1Search.trim().toLowerCase();
    return allExtractedFields.filter((f) => {
      if (s1Filter === "FLAGGED" && f.status !== "MISSING_CRITICAL" && f.confidence >= 0.85) return false;
      if (s1Filter === "VERIFIED" && f.status === "MISSING_CRITICAL") return false;
      if (!q) return true;
      return (
        f.field_name.toLowerCase().includes(q) ||
        f.period.toLowerCase().includes(q) ||
        String(f.raw_value).toLowerCase().includes(q)
      );
    });
  }, [allExtractedFields, s1Search, s1Filter]);

  const metricComments = useMemo(() => {
    if (!summary || !selectedMetric) return [];
    return summary.comments.filter((c) => c.target_id === selectedMetric.metric_code);
  }, [summary, selectedMetric]);

  const pendingOverrides = useMemo(() => {
    if (!summary?.overrides) return [];
    const curVer = summary.deal.current_version;
    return summary.overrides.filter((o) => o.version !== curVer && o.version > curVer);
  }, [summary]);

  if (!summary) {
    return (
      <BootLoader
        backendReady={backendReady}
        elapsedSec={wakeElapsedSec}
        probeCount={wakeProbeCount}
        timedOut={wakeTimedOut}
        onRetry={() => setWakeAttempt((n) => n + 1)}
      />
    );
  }

  const dealProfile = summary.deal.profile || "MAINBOARD";
  const openExceptionsCount = summary.exceptions.filter((e) => e.adjudication_status === "OPEN").length;
  const openOcrCount = summary.ocr_items.filter((o) => o.validation_status === "NEEDS_REVIEW").length;
  const icSections = summary.ic_sections || [];
  const approvedSections = icSections.filter((s) => s.reviewer_status === "APPROVED").length;
  const versionList = summary.versions || [];

  const effectivePolicyStatus =
    summary.au_policy_suite?.overall_status || summary.deal.overall_policy_status;
  const policyRuleCount = summary.au_policy_suite?.rules.length ?? summary.compliance.length;

  // 7-Stage UC2 MVP Journey status
  const mvpStages: Array<{ num: number; label: string; done: boolean; screen: ScreenId }> = [
    { num: 1, label: "Ingestion", done: summary.documents.length > 0, screen: 2 },
    { num: 2, label: "Public Inputs", done: summary.documents.some((d) => d.detected_type === "ANCHOR_LETTER" || d.detected_type === "PUBLIC_SNAPSHOT"), screen: 2 },
    { num: 3, label: "Extraction", done: allExtractedFields.length > 0, screen: 1 },
    { num: 4, label: "Analytics", done: summary.parity_summary.passed === summary.parity_summary.total, screen: 0 },
    { num: 5, label: "Compliance", done: summary.compliance.length > 0, screen: 4 },
    { num: 6, label: "Output", done: icSections.length >= 9, screen: 5 },
    { num: 7, label: "Review", done: summary.deal.approval_status === "APPROVED" || approvedSections > 0, screen: 4 },
  ];

  const navGroups: Array<{
    heading: string;
    items: Array<{ id: ScreenId; label: string; icon: React.ReactNode; badge?: string }>;
  }> = [
    {
      heading: "APPRAISAL",
      items: [
        { id: 0, label: "Deal Tear Sheet", icon: <LayoutDashboard className="w-4 h-4" /> },
        { id: 1, label: "Financials & PDF", icon: <FileSpreadsheet className="w-4 h-4" />, badge: String(summary.metrics.length) },
      ],
    },
    {
      heading: "DILIGENCE & GOVERNANCE",
      items: [
        { id: 2, label: "Data Room & Bid", icon: <Database className="w-4 h-4" />, badge: String(summary.documents.length) },
        { id: 3, label: "OCR Studio", icon: <ScanLine className="w-4 h-4" />, badge: openOcrCount > 0 ? String(openOcrCount) : undefined },
        { id: 4, label: "Policy & 4-Eyes", icon: <ShieldCheck className="w-4 h-4" />, badge: openExceptionsCount > 0 ? String(openExceptionsCount) : undefined },
      ],
    },
    {
      heading: "DELIVERABLE",
      items: [
        { id: 5, label: "IC Note Reader", icon: <BookOpen className="w-4 h-4" />, badge: `${approvedSections}/9` },
      ],
    },
  ];

  const inputDark = "bg-[#09090D] border border-white/15 text-[#F4F4F7] placeholder:text-zinc-500 focus:border-[#EC691F] outline-none";
  const subDark = "bg-[#16161F] border border-white/[0.08]";

  const activeFieldIdx = selectedMetric
    ? selectedMetric.lineage_fields.findIndex((f) => f.field_id === activeField?.field_id)
    : -1;

  const jumpToPrintedPage = (pageStr: string) => {
    if (!summary) return;
    const num = parseInt(pageStr.replace(/[^0-9]/g, ""), 10);
    if (Number.isNaN(num) || num <= 0) return;
    const rhpDoc =
      summary.documents.find((d) => d.detected_type === "RHP" && d.primary_evidence_allowed) ||
      summary.documents[0];
    if (!rhpDoc) return;
    const match = allExtractedFields.find(
      (f) => String(f.printed_page) === String(num) || f.pdf_page === num
    );
    if (match) {
      setActiveField(match);
    } else {
      setActiveField({
        field_id: `IC-JUMP-${rhpDoc.doc_id}-${num}`,
        field_name: "IC_NOTE_CITATION",
        raw_value: `p.${num}`,
        unit: rhpDoc.detected_type,
        period: "IC_NOTE_REF",
        period_date: summary.deal.as_of_date,
        basis: "VERIFIED_CITATION",
        source_doc_id: rhpDoc.doc_id,
        file_name: rhpDoc.file_name,
        detected_type: rhpDoc.detected_type,
        printed_page: String(num),
        pdf_page: num,
        confidence: 1.0,
        bbox: null,
      });
    }
    setScreen(1);
  };

  const renderFactWithCitations = (text: string) => {
    const parts = text.split(/(\[(?:RHP|DRHP|ANCHOR|POLICY|EXT)[^\]]*p\.\s*\d+[^\]]*\]|\bp\.\s*\d+\b)/gi);
    return parts.map((part, idx) => {
      const m = part.match(/p\.\s*(\d+)/i);
      if (!m) return <React.Fragment key={idx}>{part}</React.Fragment>;
      return (
        <button
          key={idx}
          type="button"
          onClick={() => jumpToPrintedPage(m[1])}
          className="mx-0.5 px-1.5 py-0.5 rounded bg-[#EC691F]/18 hover:bg-[#EC691F] border border-[#EC691F]/45 text-[#FDBA8C] hover:text-white font-mono text-[10.5px] font-semibold transition-colors"
        >
          {part} ↗
        </button>
      );
    });
  };

  return (
    <div className="h-screen flex flex-col overflow-hidden bg-[#09090D] text-[#F4F4F7]">
      {/* Opaque Fixed Top Command Bar (never bleeds or floats over scrolled cards) */}
      <header className="shrink-0 z-30 h-14 px-4 border-b border-white/[0.08] bg-[#0B0B11] flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2.5 shrink-0">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-[#EC691F] to-[#42265E] flex items-center justify-center text-white font-extrabold text-xs tracking-tight shadow-[0_0_20px_rgba(236,105,31,0.3)] border border-white/15">
              AU
            </div>
            <div className="hidden sm:block leading-none">
              <div className="text-sm font-extrabold tracking-tight text-white">AU NIRNAY</div>
              <div className="text-[10px] font-mono text-zinc-400 mt-0.5">DCM IPO TERMINAL</div>
            </div>
          </div>

          <div className="h-5 w-px bg-white/10" />

          <select
            value={dealId}
            onChange={(e) => {
              setSelectedMetric(null);
              setActiveField(null);
              setOverrideTarget(null);
              setDiffResult(null);
              setDealId(e.target.value);
            }}
            className="px-3 py-1.5 rounded-xl bg-[#16161F] border border-white/15 text-xs font-semibold text-white max-w-[190px] xl:max-w-[235px] focus:border-[#EC691F] outline-none"
          >
            {deals.map((d) => (
              <option key={d.deal_id} value={d.deal_id} className="bg-[#111117]">
                {d.issuer_name} ({d.deal_id})
              </option>
            ))}
          </select>

          <button
            disabled={isReadOnly}
            onClick={() => setShowNewDeal(true)}
            className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-[#181822] hover:bg-[#222230] disabled:opacity-40 text-zinc-200 border border-white/10 text-xs font-semibold shrink-0 transition-colors"
          >
            <Plus className="w-3.5 h-3.5 text-[#EC691F]" /> New
          </button>
        </div>

        {/* Center: Ctrl+K Quick Command Trigger */}
        <button
          onClick={() => setPaletteOpen(true)}
          className="hidden lg:flex items-center justify-between gap-3 w-56 xl:w-72 px-3 py-1.5 rounded-xl bg-[#14141D] hover:bg-[#1C1C28] border border-white/10 text-xs text-zinc-400 transition-colors"
        >
          <span className="flex items-center gap-2 truncate">
            <Search className="w-3.5 h-3.5 text-[#EC691F]" />
            Jump to metric, rule or screen...
          </span>
          <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-[#09090D] border border-white/15 font-mono text-[10px] text-zinc-300">
            <Command className="w-2.5 h-2.5" />K
          </span>
        </button>

        {/* Right: Ask RHP, Role Switcher, Export Pack */}
        <div className="flex items-center gap-2 shrink-0">
          {pendingOverrides.length > 0 && !isReadOnly && (
            <button
              onClick={() => {
                setS4Tab("FOUR_EYES");
                setScreen(4);
              }}
              className="hidden xl:inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-500/15 border border-amber-500/40 text-amber-300 text-xs font-semibold"
            >
              {pendingOverrides.length} Pending
            </button>
          )}

          <button
            onClick={() => setCopilotOpen(true)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#EC691F]/15 hover:bg-[#EC691F]/25 border border-[#EC691F]/50 text-[#FDBA8C] text-xs font-semibold transition-colors"
          >
            <Sparkles className="w-3.5 h-3.5 text-[#EC691F]" /> Ask RHP
          </button>

          <select
            value={role}
            onChange={async (e) => {
              const nextRole = e.target.value as ActorRole;
              try {
                const user = await loginAsPersona(nextRole);
                setRole(user.role);
                setActorId(user.actor_id);
                showToast("ok", `Authenticated as ${user.display_name} (JWT verified)`);
              } catch (err: any) {
                showToast("err", err.message || "Persona login failed");
              }
            }}
            className="px-2.5 py-1.5 rounded-xl bg-[#16161F] border border-white/15 text-xs font-mono font-medium text-zinc-200 outline-none"
          >
            <option value="MAKER" className="bg-[#111117]">Maker (DCM)</option>
            <option value="CHECKER" className="bg-[#111117]">Checker (4-Eyes)</option>
            <option value="AUDITOR_READONLY" className="bg-[#111117]">Auditor (RO)</option>
          </select>

          <div className="relative">
            <button
              onClick={() => setExportOpen((o) => !o)}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] text-white text-xs font-bold shadow-[0_4px_18px_rgba(236,105,31,0.3)] transition-colors"
            >
              <Download className="w-3.5 h-3.5" /> Export
            </button>
            {exportOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setExportOpen(false)} />
                <div className="absolute right-0 mt-2 w-72 rounded-2xl bg-[#16161F] border border-white/15 shadow-[0_20px_60px_rgba(0,0,0,0.85)] z-40 py-2">
                  <div className="px-3.5 py-1.5 text-[10px] font-mono uppercase tracking-wider text-zinc-400 border-b border-white/10">
                    Appraisal Pack · {summary.deal.current_version}
                  </div>
                  {[
                    { key: "excel", title: "Financial Model (.xlsx)", desc: "9-tab workbook · 106/106 cells error-free · 29/29 parity" },
                    { key: "ic_note_pdf", title: "IC Appraisal Note (.pdf)", desc: "10-section memo with 3 embedded charts" },
                    { key: "ic_note", title: "IC Appraisal Note (.docx)", desc: "Editable Word version (Section 10 blank)" },
                    { key: "exceptions", title: "Exception Report (.xlsx)", desc: "4-tab conflicts, overrides & OCR register" },
                    { key: "audit_csv", title: "SHA-256 Audit Log (.csv)", desc: `${summary.audit_chain.total} hash-linked events` },
                  ].map((item) => (
                    <button
                      key={item.key}
                      onClick={async () => {
                        setExportOpen(false);
                        try {
                          await downloadAuthenticatedArtifact(dealId, item.key, summary.deal.current_version);
                        } catch (e: any) {
                          showToast("err", e.message || "Download failed");
                        }
                      }}
                      className="w-full text-left block px-3.5 py-2.5 hover:bg-[#222230] transition-colors"
                    >
                      <div className="text-xs font-bold text-white">{item.title}</div>
                      <div className="text-[10.5px] text-zinc-400 mt-0.5">{item.desc}</div>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      </header>

      {/* 7-Stage UC2 MVP Workflow Strip */}
      <div className="px-4 py-1.5 border-b border-white/[0.07] bg-[#0B0B10] flex items-center justify-between gap-2 overflow-x-auto text-[11px] font-mono">
        <div className="flex items-center gap-1.5 shrink-0">
          <span className="text-zinc-500 mr-1">MVP FLOW:</span>
          {mvpStages.map((st, idx) => (
            <React.Fragment key={st.num}>
              <button
                onClick={() => setScreen(st.screen)}
                className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md hover:bg-white/[0.06] text-zinc-300 transition-colors"
              >
                <span className={`w-1.5 h-1.5 rounded-full ${st.done ? "bg-emerald-400" : "bg-amber-400"}`} />
                <span>
                  {st.num}.{st.label}
                </span>
              </button>
              {idx < mvpStages.length - 1 && <span className="text-zinc-600">→</span>}
            </React.Fragment>
          ))}
        </div>
        <span className="hidden xl:inline text-zinc-500 shrink-0">
          {effectivePolicyStatus} · {summary.parity_summary.passed}/{summary.parity_summary.total} Parity
        </span>
      </div>

      {/* Guided 90s Judge Tour Bar */}
      <JudgeTourBar
        visible={showTour}
        appMode={summary.app_mode}
        onDismiss={() => setShowTour(false)}
        onStepPdfLineage={() => {
          const hasM21 = summary.metrics.some((m) => m.metric_code === "M-21" && m.lineage_fields.length > 0);
          jumpToMetric(hasM21 ? "M-21" : "M-03");
          showToast("ok", "Tour 1/3: Highlighted verified PDF cell on the right with formula parity proof in the center inspector.");
        }}
        onStepCopilot={() => {
          setCopilotOpen(true);
          showToast("ok", "Tour 2/3: Test 'Should AU Bank bid?' to trigger GOVERNANCE_GUARD, or click any [RHP p.xxx] chip.");
        }}
        onStepGovernance={() => {
          setS4Tab("POLICY");
          setScreen(4);
          showToast("ok", "Tour 3/3: Toggle 'Universal Bank Transition', test Maker self-approval (HTTP 409), or switch to Auditor Read-Only.");
        }}
      />

      {/* Read-Only Access Control Banner */}
      {isReadOnly && (
        <div className="px-4 py-1.5 bg-[#42265E] border-b border-white/15 text-white text-xs font-mono flex items-center justify-between">
          <span className="flex items-center gap-2">
            <Eye className="w-3.5 h-3.5 text-[#EC691F]" />
            AUDITOR_READONLY — Write endpoints locked (HTTP 403); RESTRICTED documents &amp; internal CME balances masked.
          </span>
          <span className="text-[#FDBA8C]">SHA-256 Chain Verifiable</span>
        </div>
      )}

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 max-w-md px-4 py-3 rounded-xl border shadow-2xl text-xs font-mono flex items-center gap-3 backdrop-blur-md ${
            toast.kind === "ok"
              ? "bg-emerald-950/95 border-emerald-500/50 text-emerald-200"
              : "bg-rose-950/95 border-rose-500/50 text-rose-200"
          }`}
        >
          <span>{toast.msg}</span>
          <button onClick={() => setToast(null)} className="opacity-70 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Body: Independent Scroll Zones (Left Rail + Main Content) */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        <aside className="w-56 shrink-0 border-r border-white/[0.08] bg-[#0B0B11] flex flex-col justify-between overflow-y-auto py-4 px-3">
          <nav className="space-y-5">
            {navGroups.map((grp) => (
              <div key={grp.heading} className="space-y-1">
                <div className="px-2.5 text-[10px] font-mono font-semibold uppercase tracking-widest text-zinc-500">
                  {grp.heading}
                </div>
                {grp.items.map((item) => {
                  const active = screen === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => setScreen(item.id)}
                      className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-semibold transition-all ${
                        active
                          ? "bg-[#42265E] text-white border border-[#EC691F]/50 shadow-[0_4px_16px_rgba(66,38,94,0.4)]"
                          : "text-zinc-400 hover:bg-[#16161F] hover:text-white border border-transparent"
                      }`}
                    >
                      <span className="flex items-center gap-2.5">
                        <span className={active ? "text-[#EC691F]" : "text-zinc-500"}>{item.icon}</span>
                        {item.label}
                      </span>
                      {item.badge && (
                        <span
                          className={`px-1.5 py-0.5 rounded-md text-[10px] font-mono ${
                            active ? "bg-[#EC691F]/25 text-[#FDBA8C]" : "bg-[#16161F] text-zinc-400"
                          }`}
                        >
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            ))}
          </nav>

          <div className="space-y-2">
            <button
              onClick={() => setShowTour((v) => !v)}
              className="w-full px-3 py-2 rounded-xl bg-[#16161F] hover:bg-[#1F1F2B] border border-white/10 text-[11px] font-semibold text-zinc-200 flex items-center justify-center gap-1.5 transition-colors"
            >
              <Compass className="w-3.5 h-3.5 text-[#EC691F]" />
              {showTour ? "Hide 90s Judge Tour" : "Launch 90s Judge Tour"}
            </button>

            <div className="p-3 rounded-xl bg-[#121219] border border-white/[0.08] text-[10.5px] font-mono space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-zinc-500">LibreOffice</span>
                <span className="text-emerald-400 font-bold">
                  {summary.parity_summary.passed}/{summary.parity_summary.total} ✓
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-zinc-500">Audit Chain</span>
                <span className={summary.audit_chain.intact ? "text-emerald-400 font-bold" : "text-rose-400 font-bold"}>
                  {summary.audit_chain.intact ? `INTACT (${summary.audit_chain.total})` : "TAMPERED"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-zinc-500">Mode</span>
                <span className="text-[#FDBA8C] font-semibold">{summary.app_mode}</span>
              </div>
              {summary.app_mode === "SANDBOX" && (
                <div className="pt-1.5 border-t border-white/[0.07] text-[9.5px] font-sans text-zinc-400 leading-snug">
                  Public cloud sandbox resets after 15m idle; restricted Policy/CME/CRISIL files run strictly in Local Bank mode.
                </div>
              )}
            </div>
          </div>
        </aside>

        <main className="flex-1 min-w-0 overflow-y-auto">
          {screen === 0 && (
            <DealOverview
              summary={summary}
              isReadOnly={isReadOnly}
              onJumpToMetric={jumpToMetric}
              onOpenScreen={(s) => setScreen(s)}
              onOpenCopilot={() => setCopilotOpen(true)}
              onAdvanceLifecycle={async (stage) => {
                try {
                  await updateDealLifecycle(dealId, stage);
                  showToast("ok", `Lifecycle advanced to ${stage}`);
                  await reload();
                } catch (e: any) {
                  showToast("err", e.message || "Failed to update lifecycle");
                }
              }}
            />
          )}

          {/* SCREEN 1: 3-ZONE FINANCIALS, EXTRACTED FIELD REGISTRY & PDF LINEAGE */}
          {screen === 1 && (
            <div className="grid grid-cols-12 min-h-0" style={{ height: "calc(100vh - 88px)" }}>
              {/* Zone 1 (4 cols): Searchable Metrics & Extracted Field Registry */}
              <div className="col-span-4 border-r border-white/[0.08] bg-[#0D0D13] flex flex-col min-h-0">
                <div className="p-3 border-b border-white/[0.08] bg-[#12121A] space-y-2">
                  {/* Segmented Tab Switcher */}
                  <div className="grid grid-cols-2 gap-1 p-1 rounded-xl bg-[#09090D] border border-white/10 text-[11px] font-bold">
                    <button
                      onClick={() => setS1Tab("METRICS")}
                      className={`py-1.5 rounded-lg transition-colors ${
                        s1Tab === "METRICS" ? "bg-[#EC691F] text-white" : "text-zinc-400 hover:text-white"
                      }`}
                    >
                      Metrics ({summary.metrics.length})
                    </button>
                    <button
                      onClick={() => setS1Tab("FIELDS")}
                      className={`py-1.5 rounded-lg transition-colors ${
                        s1Tab === "FIELDS" ? "bg-[#EC691F] text-white" : "text-zinc-400 hover:text-white"
                      }`}
                    >
                      Field Registry ({allExtractedFields.length})
                    </button>
                  </div>

                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-zinc-500 absolute left-2.5 top-2" />
                    <input
                      value={s1Search}
                      onChange={(e) => setS1Search(e.target.value)}
                      placeholder={s1Tab === "METRICS" ? "Filter metrics..." : "Filter extracted fields..."}
                      className={`w-full pl-8 pr-2.5 py-1.5 rounded-lg text-xs ${inputDark}`}
                    />
                  </div>

                  <div className="flex flex-wrap gap-1 text-[10px] font-mono">
                    {(["ALL", "VERIFIED", "GUARDED", "FLAGGED"] as const).map((fl) => (
                      <button
                        key={fl}
                        onClick={() => setS1Filter(fl)}
                        className={`px-2 py-0.5 rounded-md border ${
                          s1Filter === fl
                            ? "bg-[#42265E] border-[#EC691F]/50 text-white font-bold"
                            : "bg-[#16161F] border-white/10 text-zinc-400"
                        }`}
                      >
                        {fl}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex-1 overflow-auto divide-y divide-white/[0.06]">
                  {s1Tab === "METRICS"
                    ? filteredMetrics.map((m) => {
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
                              isSel ? "bg-[#42265E]/40 border-l-2 border-[#EC691F]" : "hover:bg-[#16161F]"
                            }`}
                          >
                            <div className="min-w-0">
                              <div className="text-xs font-semibold text-white truncate">{m.metric_name}</div>
                              <div className="text-[10.5px] truncate mt-0.5 text-zinc-400">{m.lineage_note}</div>
                            </div>
                            <div className="text-right shrink-0">
                              <div className="text-xs font-mono font-bold text-white">{m.display_value}</div>
                              <div
                                className={`text-[10px] font-medium ${
                                  st.tone === "ok" ? "text-emerald-400" : st.tone === "err" ? "text-rose-400" : "text-amber-300"
                                }`}
                              >
                                {st.label}
                              </div>
                            </div>
                          </button>
                        );
                      })
                    : filteredFields.map((ef) => {
                        const active = activeField?.field_id === ef.field_id;
                        const isMissing = ef.status === "MISSING_CRITICAL";
                        return (
                          <button
                            key={ef.field_id}
                            onClick={() => {
                              if (!isMissing) setActiveField(ef);
                            }}
                            className={`w-full text-left px-3.5 py-2.5 transition-colors flex items-center justify-between gap-2 ${
                              active ? "bg-[#42265E]/40 border-l-2 border-[#EC691F]" : "hover:bg-[#16161F]"
                            }`}
                          >
                            <div className="min-w-0">
                              <div className="text-xs font-semibold text-white truncate">
                                {ef.field_name.replace(/_/g, " ")}
                              </div>
                              <div className="text-[10.5px] font-mono text-zinc-400 mt-0.5">
                                {ef.period} · {ef.detected_type} p.{ef.printed_page || ef.pdf_page}
                              </div>
                            </div>
                            <div className="text-right shrink-0 font-mono">
                              <div className={`text-xs font-bold ${isMissing ? "text-rose-400" : "text-white"}`}>
                                {ef.raw_value}
                              </div>
                              <div className="text-[10px] text-zinc-400">
                                {isMissing ? ef.criticality : `${Math.round((ef.confidence || 1) * 100)}% conf`}
                              </div>
                            </div>
                          </button>
                        );
                      })}
                </div>
              </div>

              {/* Zone 2 (3 cols): Dedicated Metric & Governance Inspector */}
              <div className="col-span-3 border-r border-white/[0.08] bg-[#101017] p-4 overflow-auto space-y-4">
                {selectedMetric ? (
                  <>
                    <div className="space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-[#181822] border border-white/10 text-zinc-400">
                          {selectedMetric.metric_code} · {selectedMetric.sheet_target}!{selectedMetric.excel_cell}
                        </span>
                        <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 font-mono text-[10px] font-bold">
                          Parity Δ={selectedMetric.parity_delta}
                        </span>
                      </div>
                      <h2 className="text-sm font-bold text-white pt-1">{selectedMetric.metric_name}</h2>
                      <div className="flex items-center justify-between gap-2">
                        <div className="text-2xl font-extrabold font-mono text-[#EC691F]">{selectedMetric.display_value}</div>
                        <button
                          disabled={evidenceLoading}
                          onClick={() => openEvidenceTrace(selectedMetric.metric_code)}
                          className="px-2 py-1 rounded-lg bg-[#1E192E] hover:bg-[#2A2242] border border-[#A78BFA]/35 text-[10px] font-mono text-zinc-200"
                        >
                          Trace 6-Hop Lineage
                        </button>
                      </div>
                    </div>

                    {/* Unrounded Formula Proof Card */}
                    <div className={`p-3 rounded-xl space-y-1.5 ${subDark}`}>
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                        Deterministic Excel Formula
                      </div>
                      <div className="text-[11px] font-mono text-zinc-200 break-all">{selectedMetric.formula_excel}</div>
                      <div className="text-[10.5px] font-mono text-zinc-400">
                        LibreOffice Calc: <span className="text-emerald-400">{selectedMetric.libreoffice_value}</span>
                      </div>
                    </div>

                    {/* Source Lineage Inputs + Prev/Next Input Cycler */}
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                          Source Inputs ({selectedMetric.lineage_fields.length})
                        </span>
                        {selectedMetric.lineage_fields.length > 1 && (
                          <div className="flex items-center gap-1">
                            <button
                              onClick={() => {
                                const len = selectedMetric.lineage_fields.length;
                                const next = (activeFieldIdx - 1 + len) % len;
                                setActiveField(selectedMetric.lineage_fields[next]);
                              }}
                              className="p-1 rounded bg-[#181822] hover:bg-[#222230] border border-white/10"
                              title="Previous input page"
                            >
                              <ChevronLeft className="w-3 h-3" />
                            </button>
                            <button
                              onClick={() => {
                                const len = selectedMetric.lineage_fields.length;
                                const next = (activeFieldIdx + 1) % len;
                                setActiveField(selectedMetric.lineage_fields[next]);
                              }}
                              className="p-1 rounded bg-[#181822] hover:bg-[#222230] border border-white/10"
                              title="Next input page"
                            >
                              <ChevronRight className="w-3 h-3" />
                            </button>
                          </div>
                        )}
                      </div>

                      <div className="space-y-1.5">
                        {selectedMetric.lineage_fields.map((lf) => {
                          const active = activeField?.field_id === lf.field_id;
                          const matchingOv = (summary.overrides || []).find(
                            (o) => o.field_name === lf.field_name && o.period === lf.period
                          );
                          return (
                            <div
                              key={lf.field_id}
                              className={`rounded-xl border text-[11px] font-mono flex items-center justify-between ${
                                active
                                  ? "bg-[#42265E]/50 border-[#EC691F] text-white"
                                  : "bg-[#16161F] border-white/[0.08] text-zinc-300"
                              }`}
                            >
                              <button onClick={() => setActiveField(lf)} className="flex-1 text-left px-2.5 py-2 min-w-0">
                                <div className="truncate font-semibold">{lf.field_name.replace(/_/g, " ")}</div>
                                <div className="text-[10px] text-zinc-400">
                                  {lf.period} · p.{lf.printed_page || lf.pdf_page} → <strong className="text-white">{lf.raw_value}</strong>
                                  {matchingOv && <span className="text-[#FDBA8C]"> (→ {matchingOv.override_value})</span>}
                                </div>
                              </button>
                              {!isReadOnly && (
                                <button
                                  title="Override input value"
                                  onClick={() => {
                                    setOverrideTarget(lf);
                                    setOverrideVal(matchingOv ? matchingOv.override_value : lf.raw_value);
                                    setOverrideReason("");
                                  }}
                                  className="px-2.5 py-3 border-l border-white/10 hover:bg-white/10 text-zinc-300"
                                >
                                  <Edit3 className="w-3.5 h-3.5" />
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    {/* Immutable Override Drawer */}
                    {overrideTarget && !isReadOnly && (
                      <div className="p-3 rounded-xl bg-[#EC691F]/12 border border-[#EC691F]/45 space-y-2 text-xs">
                        <div className="flex items-center justify-between font-mono">
                          <span className="font-bold text-[#FDBA8C] truncate">
                            Override {overrideTarget.field_name}
                          </span>
                          <button onClick={() => setOverrideTarget(null)}><X className="w-3.5 h-3.5" /></button>
                        </div>
                        <div className="text-[10.5px] font-mono text-zinc-400">
                          Original: <strong className="text-white">{overrideTarget.raw_value} {overrideTarget.unit}</strong> (preserved)
                        </div>
                        <input
                          value={overrideVal}
                          onChange={(e) => setOverrideVal(e.target.value)}
                          placeholder={`New value (${overrideTarget.unit})`}
                          className={`w-full px-2.5 py-1.5 rounded-lg font-mono ${inputDark}`}
                        />
                        <input
                          value={overrideReason}
                          onChange={(e) => setOverrideReason(e.target.value)}
                          placeholder="Mandatory rationale..."
                          className={`w-full px-2.5 py-1.5 rounded-lg ${inputDark}`}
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
                              showToast("ok", `Override ${res.override_id} queued for ${res.applies_to_version}.`);
                              setOverrideTarget(null);
                              await reload();
                            } catch (e: any) {
                              showToast("err", e.message);
                            }
                          }}
                          className="w-full py-1.5 rounded-lg bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white font-bold"
                        >
                          Save Immutable Override
                        </button>
                      </div>
                    )}

                    {/* Reviewer Notes */}
                    <div className="space-y-2 pt-2 border-t border-white/[0.08]">
                      <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                        <MessageSquare className="w-3 h-3" /> Reviewer Notes ({metricComments.length})
                      </div>
                      {!isReadOnly && (
                        <div className="flex gap-1.5">
                          <input
                            value={commentText}
                            onChange={(e) => setCommentText(e.target.value)}
                            placeholder="Add note..."
                            className={`flex-1 px-2.5 py-1.5 rounded-lg text-xs ${inputDark}`}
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
                            className="px-3 py-1.5 rounded-lg bg-[#42265E] hover:bg-[#57327A] disabled:opacity-40 text-white text-xs font-semibold"
                          >
                            Post
                          </button>
                        </div>
                      )}
                      {metricComments.map((cm) => (
                        <div key={cm.comment_id} className="p-2.5 rounded-lg bg-[#16161F] border border-white/[0.08] text-xs">
                          <div className="flex items-center justify-between text-[10px] font-mono mb-0.5 text-zinc-400">
                            <span className="text-[#FDBA8C] font-bold">{cm.author_id}</span>
                            <span>{cm.created_at.slice(0, 16).replace("T", " ")}</span>
                          </div>
                          <div className="text-zinc-200">{cm.body}</div>
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <div className="text-xs text-zinc-400">Select a metric or extracted field to inspect lineage.</div>
                )}
              </div>

              {/* Zone 3 (5 cols): Dark Institutional PDF Lineage Canvas */}
              <div className="col-span-5 flex flex-col min-h-0 bg-[#09090D]">
                {activeField && (
                  <div className="px-3.5 py-2 border-b border-white/[0.08] bg-[#13131C] flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2 min-w-0">
                      <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                      <span className="font-bold text-white truncate">{activeField.field_name.replace(/_/g, " ")}</span>
                      <span className="px-2 py-0.5 rounded bg-[#EC691F] text-white font-mono font-bold text-[11px] shrink-0">
                        {activeField.raw_value}
                      </span>
                    </div>
                    <span className="font-mono text-[10.5px] text-zinc-400">
                      {activeField.detected_type} p.{activeField.printed_page || activeField.pdf_page} · {Math.round((activeField.confidence || 1) * 100)}% conf
                    </span>
                  </div>
                )}
                <div className="flex-1 min-h-0">
                  <PdfSourceViewer field={activeField} />
                </div>
              </div>
            </div>
          )}

          {/* SCREEN 2: DRAG-AND-DROP DATA ROOM & LIVE BID SIMULATOR */}
          {screen === 2 && (
            <div className="p-6 max-w-7xl mx-auto w-full space-y-5">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                {/* Drag-and-Drop Ingestion Studio */}
                <div className="au-card rounded-2xl p-5 space-y-3">
                  <div className="flex items-center gap-2 text-sm font-bold text-white">
                    <Upload className="w-4 h-4 text-[#EC691F]" /> Ingest Filing / Policy / Template
                  </div>

                  <label
                    onDragOver={(e) => {
                      e.preventDefault();
                      if (!isReadOnly) setDragActive(true);
                    }}
                    onDragLeave={() => setDragActive(false)}
                    onDrop={(e) => {
                      e.preventDefault();
                      setDragActive(false);
                      if (!isReadOnly && e.dataTransfer.files?.[0]) {
                        setUploadFile(e.dataTransfer.files[0]);
                      }
                    }}
                    className={`block rounded-xl border-2 border-dashed p-4 text-center cursor-pointer transition-colors ${
                      dragActive
                        ? "border-[#EC691F] bg-[#EC691F]/10"
                        : "border-white/15 bg-[#16161F] hover:border-[#EC691F]/50"
                    } ${isReadOnly ? "opacity-40 pointer-events-none" : ""}`}
                  >
                    <input
                      type="file"
                      disabled={isReadOnly}
                      onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                      className="hidden"
                    />
                    <Upload className="w-5 h-5 mx-auto text-[#EC691F] mb-1" />
                    <div className="text-xs font-semibold text-white truncate">
                      {uploadFile ? uploadFile.name : "Drop PDF / CSV / XLSX here or click to browse"}
                    </div>
                    <div className="text-[10px] font-mono text-zinc-400 mt-0.5">
                      {uploadFile ? `${(uploadFile.size / 1024).toFixed(1)} KB ready` : "RHP, DRHP, Anchor, Policy, Price Band, Templates"}
                    </div>
                  </label>

                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div>
                      <label className="block text-[10px] mb-1 text-zinc-400">Document Type</label>
                      <select disabled={isReadOnly} value={uploadType} onChange={(e) => setUploadType(e.target.value)} className={`w-full px-2.5 py-1.5 rounded-lg ${inputDark}`}>
                        <option value="AUTO" className="bg-[#111117]">Auto Detect</option>
                        <option value="RHP" className="bg-[#111117]">RHP</option>
                        <option value="DRHP" className="bg-[#111117]">DRHP</option>
                        <option value="ANCHOR_LETTER" className="bg-[#111117]">Anchor Letter</option>
                        <option value="PRICE_BAND_AD" className="bg-[#111117]">Price Band Ad (OCR)</option>
                        <option value="CME_SUMMARY" className="bg-[#111117]">CME / Pillar 3</option>
                        <option value="RATING_RATIONALE" className="bg-[#111117]">Rating Rationale</option>
                        <option value="INVESTMENT_POLICY" className="bg-[#111117]">Investment Policy</option>
                        <option value="PUBLIC_SNAPSHOT" className="bg-[#111117]">Public Snapshot (CSV)</option>
                        <option value="SAMPLE_NOTE" className="bg-[#111117]">Output Template (.xlsx/.docx)</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] mb-1 text-zinc-400">Source Owner</label>
                      <select disabled={isReadOnly} value={uploadOwner} onChange={(e) => setUploadOwner(e.target.value)} className={`w-full px-2.5 py-1.5 rounded-lg ${inputDark}`}>
                        <option value="SEBI / BRLM" className="bg-[#111117]">SEBI / BRLM</option>
                        <option value="BSE / NSE Exchange" className="bg-[#111117]">BSE / NSE Exchange</option>
                        <option value="Credit Rating Agency" className="bg-[#111117]">Credit Rating Agency</option>
                        <option value="AU DCM Policy" className="bg-[#111117]">AU DCM Policy</option>
                        <option value="Public Portal Snapshot" className="bg-[#111117]">Public Portal Snapshot</option>
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div>
                      <label className="block text-[10px] mb-1 text-zinc-400">Confidentiality</label>
                      <select disabled={isReadOnly} value={uploadConf} onChange={(e) => setUploadConf(e.target.value)} className={`w-full px-2.5 py-1.5 rounded-lg ${inputDark}`}>
                        <option value="PUBLIC" className="bg-[#111117]">PUBLIC</option>
                        <option value="INTERNAL" className="bg-[#111117]">INTERNAL</option>
                        <option value="RESTRICTED" disabled={summary.app_mode === "SANDBOX"} className="bg-[#111117]">
                          {summary.app_mode === "SANDBOX" ? "RESTRICTED (Blocked)" : "RESTRICTED"}
                        </option>
                      </select>
                    </div>
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label className="text-[10px] text-zinc-400">Retrieval UTC</label>
                        {!isReadOnly && (
                          <button
                            type="button"
                            onClick={() => setUploadTs(new Date().toISOString().slice(0, 19) + "Z")}
                            className="text-[10px] font-mono text-[#EC691F] hover:underline"
                          >
                            Now
                          </button>
                        )}
                      </div>
                      <input disabled={isReadOnly} value={uploadTs} onChange={(e) => setUploadTs(e.target.value)} placeholder="2026-12-16T10:00:00Z" className={`w-full px-2.5 py-1.5 rounded-lg text-[11px] font-mono ${inputDark}`} />
                    </div>
                  </div>

                  <button
                    disabled={isReadOnly || !uploadFile}
                    onClick={async () => {
                      if (!uploadFile) return;
                      try {
                        const res = await uploadDocument(dealId, uploadFile, uploadType, uploadConf, uploadTs, actorId, role, uploadOwner);
                        showToast("ok", `Ingested ${res.file_name} (${uploadOwner}) as ${res.detected_type} (${res.extracted_count} fields).`);
                        setUploadFile(null);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="w-full py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white font-bold text-xs"
                  >
                    Upload &amp; Extract Document
                  </button>
                </div>

                {/* Appraisal Compiler Card */}
                <div className="au-card rounded-2xl p-5 flex flex-col justify-between space-y-3">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2 text-sm font-bold text-white">
                        <Play className="w-4 h-4 text-emerald-400" /> Appraisal Compiler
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
                            className={`px-2 py-0.5 rounded-lg border ${
                              dealProfile === prof ? "bg-[#EC691F] border-[#EC691F] text-white font-bold" : `${subDark} text-zinc-300`
                            }`}
                          >
                            {prof}
                          </button>
                        ))}
                      </div>
                    </div>
                    <p className="text-xs text-zinc-400 leading-relaxed">
                      Compiles the 9-tab Excel workbook, runs Headless LibreOffice formula parity, evaluates Policy/CME rules, and exports Word &amp; PDF IC Notes.
                    </p>
                    <div className="space-y-1.5 text-xs text-zinc-200">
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
                      <div className="p-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-[11px] font-mono text-emerald-300">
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
                        const msg = `Done in ${res.timings.total_sec}s · Parity ${res.parity} · Policy ${res.overall_policy}`;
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
                    className="w-full py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-bold text-xs flex items-center justify-center gap-1.5"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${pipelineRunning ? "animate-spin" : ""}`} />
                    {pipelineRunning ? "Compiling..." : `Run Full Pipeline (${summary.deal.current_version})`}
                  </button>
                </div>
              </div>

              <AuTreasuryPanel
                dealId={dealId}
                actorId={actorId}
                role={role}
                isReadOnly={isReadOnly}
                initialBidRoute={summary.deal.bid_route}
                initialStopLossWaiver={Boolean(summary.deal.stop_loss_waiver)}
                capPrice={summary.sensitivity_inputs?.cap_price || 700}
                treasury={summary.au_treasury}
                policySuite={summary.au_policy_suite}
                onSimulated={async (msg) => {
                  showToast("ok", msg);
                  await reload();
                }}
                onError={(msg) => showToast("err", msg)}
              />

              <div className="au-card rounded-2xl overflow-hidden">
                <div className="px-5 py-3 border-b border-white/[0.08] flex items-center justify-between">
                  <div className="text-xs font-bold uppercase tracking-wider text-white">Ingested Source Register ({summary.documents.length} files)</div>
                  <div className="text-[11px] font-mono text-zinc-400">As-Of {summary.deal.as_of_date}</div>
                </div>
                <table className="w-full text-xs">
                  <thead className="font-mono text-[11px] bg-[#16161F] text-zinc-400">
                    <tr>
                      <th className="text-left px-4 py-2.5">Doc ID</th>
                      <th className="text-left px-4 py-2.5">File Name</th>
                      <th className="text-left px-4 py-2.5">Type</th>
                      <th className="text-left px-4 py-2.5">Filing Date</th>
                      <th className="text-left px-4 py-2.5">Source Owner</th>
                      <th className="text-left px-4 py-2.5">Primary</th>
                      <th className="text-left px-4 py-2.5">Confidentiality</th>
                      <th className="text-left px-4 py-2.5">Retrieval UTC / Freshness</th>
                      <th className="text-left px-4 py-2.5">SHA-256</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06] font-mono">
                    {summary.documents.map((d) => (
                      <tr key={d.doc_id} className="hover:bg-[#181822]/70">
                        <td className="px-4 py-2.5 font-semibold text-[#FDBA8C]">{d.doc_id}</td>
                        <td className={`px-4 py-2.5 font-sans ${d.redacted ? "text-rose-400 italic" : "text-white"}`}>{d.file_name}</td>
                        <td className="px-4 py-2.5"><span className="px-2 py-0.5 rounded-md bg-[#42265E] text-white">{d.detected_type}</span></td>
                        <td className="px-4 py-2.5 text-zinc-300">{d.filing_date}</td>
                        <td className="px-4 py-2.5 text-zinc-300 font-sans">{d.source_owner || "Issuer / BRLM"}</td>
                        <td className="px-4 py-2.5">{d.primary_evidence_allowed ? <span className="text-emerald-400">YES</span> : <span className="text-rose-400">REF ONLY</span>}</td>
                        <td className="px-4 py-2.5 text-zinc-400">{d.confidentiality}</td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-1.5">
                            {d.stale_24h ? <span className="text-rose-400 font-bold">STALE</span> : <span className="text-emerald-400">FRESH</span>}
                            <span className="text-[10px] text-zinc-400 whitespace-nowrap">{String(d.retrieval_ts || "—").slice(0, 25)}</span>
                          </div>
                        </td>
                        <td className="px-4 py-2.5 text-zinc-500">{String(d.sha256_checksum || "").slice(0, 12)}…</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* SCREEN 3: OCR ZOOM STUDIO */}
          {screen === 3 && (
            <div className="p-6 max-w-6xl mx-auto w-full space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-white">OCR &amp; Dual-Parser Verification Studio</h2>
                  <p className="text-xs text-zinc-400">Inspect scanned Policy clauses and Price-Band advertisements with zoomable crop verification.</p>
                </div>
                <div className="flex items-center gap-1.5 font-mono text-xs">
                  <button onClick={() => setOcrZoom((z) => Math.max(1, Number((z - 0.25).toFixed(2))))} className="p-1.5 rounded-lg bg-[#16161F] border border-white/10 hover:border-[#EC691F]/50"><ZoomOut className="w-3.5 h-3.5" /></button>
                  <span className="px-2.5 py-1 rounded-lg bg-[#16161F] border border-white/10">{Math.round(ocrZoom * 100)}%</span>
                  <button onClick={() => setOcrZoom((z) => Math.min(2, Number((z + 0.25).toFixed(2))))} className="p-1.5 rounded-lg bg-[#16161F] border border-white/10 hover:border-[#EC691F]/50"><ZoomIn className="w-3.5 h-3.5" /></button>
                  <button onClick={() => setOcrZoom(1)} className="p-1.5 rounded-lg bg-[#16161F] border border-white/10 hover:border-[#EC691F]/50"><RotateCcw className="w-3.5 h-3.5" /></button>
                </div>
              </div>

              {summary.ocr_items.length === 0 && (
                <div className="au-card rounded-2xl p-10 text-center space-y-2">
                  <ScanLine className="w-7 h-7 mx-auto text-[#EC691F]" />
                  <div className="text-sm font-bold text-white">All Digital Tables Verified Automatically — 0 Pending Scanned OCR Items</div>
                  <p className="text-xs text-zinc-400 max-w-md mx-auto">
                    Upload a scanned Price Band Advertisement or Policy PDF in the Data Room to trigger RapidOCR crop extraction and dual-parser human verification.
                  </p>
                </div>
              )}

              {summary.ocr_items.map((it) => (
                <div key={it.item_id} className="au-card rounded-2xl p-5 grid grid-cols-12 gap-5">
                  <div className="col-span-7 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-[#FDBA8C]">{it.clause_anchor}</span>
                        <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${it.source_file.toLowerCase().includes("synthetic") ? "bg-amber-500/20 text-amber-300 border border-amber-500/30" : "bg-[#42265E]/70 text-purple-200 border border-purple-400/30"}`}>
                          {it.source_file.toLowerCase().includes("synthetic") ? "SYNTHETIC" : "FILING"}
                        </span>
                      </div>
                      <span className="text-zinc-400">{it.source_file} (p.{it.pdf_page}) · {it.item_id}</span>
                    </div>
                    <div className="au-ocr-grid rounded-xl p-3 border border-white/15 overflow-auto max-h-56">
                      <AuthCropImage
                        cropPath={it.crop_png_path}
                        alt={it.clause_anchor}
                        zoom={ocrZoom}
                        onLoadError={(failed) => setOcrCropFailed((prev) => ({ ...prev, [it.item_id]: failed }))}
                      />
                    </div>
                    <div className={`text-xs font-mono p-2.5 rounded-xl text-zinc-200 ${subDark}`}>{it.extracted_text}</div>
                  </div>
                  <div className="col-span-5 flex flex-col justify-between space-y-2.5 text-xs font-mono">
                    <div className={`p-3 rounded-xl space-y-1 ${subDark}`}>
                      <div>OCR: <b className="text-white">{it.s_ocr}</b> · Agree: <b className="text-white">{it.s_agree}</b> · Conf: <b className="text-rose-400">{it.confidence}</b></div>
                      <div>Status: <b className={it.validation_status === "HUMAN_VERIFIED" ? "text-emerald-400" : "text-amber-300"}>{it.validation_status}</b></div>
                    </div>
                    <div>
                      <label className="block text-[10px] font-sans mb-1 text-zinc-400">Confirmed / Corrected Value</label>
                      <input disabled={isReadOnly} value={ocrValues[it.item_id] ?? it.extracted_value} onChange={(e) => setOcrValues({ ...ocrValues, [it.item_id]: e.target.value })} className={`w-full px-3 py-1.5 rounded-lg ${inputDark}`} />
                    </div>
                    <input
                      disabled={isReadOnly}
                      value={ocrReasons[it.item_id] ?? ""}
                      placeholder="Enter reviewer rationale after inspecting the source image..."
                      aria-label={`Reviewer rationale for ${it.clause_anchor}`}
                      onChange={(e) => setOcrReasons({ ...ocrReasons, [it.item_id]: e.target.value })}
                      className={`px-3 py-1.5 rounded-lg font-sans ${inputDark}`}
                    />
                    <div className="flex gap-2">
                      <button
                        disabled={isReadOnly || Boolean(ocrCropFailed[it.item_id]) || !(ocrReasons[it.item_id] || "").trim()}
                        title={ocrCropFailed[it.item_id] ? "Cannot visually confirm while source crop image is unavailable" : "Confirm extracted value with rationale"}
                        onClick={async () => {
                          try {
                            const val = ocrValues[it.item_id] ?? it.extracted_value;
                            const rsn = (ocrReasons[it.item_id] || "").trim();
                            if (!rsn) {
                              showToast("err", "Please enter a reviewer rationale before confirming.");
                              return;
                            }
                            await postJson(`/api/v1/ocr/${it.item_id}/verify`, { confirmed_value: val, clause_anchor: it.clause_anchor, reason: rsn, action: "CONFIRM" }, actorId, role);
                            showToast("ok", `Confirmed ${it.item_id} (${val})`);
                            await reload();
                          } catch (e: any) {
                            showToast("err", e.message);
                          }
                        }}
                        className="flex-1 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-bold"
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
                        className="flex-1 py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white font-bold"
                      >
                        Override
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* SCREEN 4: 4-TAB GOVERNANCE VAULT */}
          {screen === 4 && (
            <div className="p-6 max-w-7xl mx-auto w-full space-y-5">
              {/* 4 Sub-Tab Bar */}
              <div className="flex flex-wrap items-center gap-2 border-b border-white/10 pb-3">
                {(
                  [
                    { id: "POLICY", label: "Policy & RBI 2025 CME Matrix", count: policyRuleCount },
                    { id: "CONFLICTS", label: "Conflict Arbitrator", count: summary.exceptions.length },
                    { id: "FOUR_EYES", label: "4-Eyes Dual-Key Vault & Diff", count: versionList.length },
                    { id: "AUDIT", label: "SHA-256 Audit Ledger", count: summary.audit_chain.total },
                  ] as const
                ).map((t) => (
                  <button
                    key={t.id}
                    onClick={() => setS4Tab(t.id)}
                    className={`px-3.5 py-2 rounded-xl text-xs font-bold flex items-center gap-2 transition-colors ${
                      s4Tab === t.id
                        ? "bg-[#EC691F] text-white shadow-[0_4px_16px_rgba(236,105,31,0.3)]"
                        : "bg-[#14141D] hover:bg-[#1C1C28] border border-white/10 text-zinc-300"
                    }`}
                  >
                    <span>{t.label}</span>
                    <span className={`px-1.5 py-0.5 rounded font-mono text-[10px] ${s4Tab === t.id ? "bg-black/25 text-white" : "bg-[#09090D] text-zinc-400"}`}>
                      {t.count}
                    </span>
                  </button>
                ))}
              </div>

              {s4Tab === "POLICY" && (
                <AuPolicyMatrixPanel
                  dealId={dealId}
                  actorId={actorId}
                  role={role}
                  isReadOnly={isReadOnly}
                  bidCr={summary.au_treasury?.application_bid_cr || summary.deal.proposed_bid_cr}
                  bidRoute={summary.deal.bid_route}
                  suite={summary.au_policy_suite}
                  onBankModeChanged={async (label) => {
                    showToast("ok", `Switched RBI CME mode to ${label}`);
                    await reload();
                  }}
                  onError={(msg) => showToast("err", msg)}
                />
              )}

              {s4Tab === "CONFLICTS" && (
                <div className="au-card rounded-2xl p-5 space-y-3">
                  <div className="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-2">
                    <ShieldAlert className="w-4 h-4 text-rose-400" /> Source Hierarchy Conflict Arbitrator (R1 RHP &gt; R2 Exchange &gt; R3 Anchor &gt; R4 Policy)
                  </div>
                  <div className="space-y-2.5">
                    {summary.exceptions.map((ex) => (
                      <div key={ex.exception_id} className={`p-4 rounded-xl space-y-2.5 ${subDark}`}>
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-white">{ex.category.replace(/_/g, " ")}</span>
                            <span className={`px-2 py-0.5 rounded-md font-bold text-[10px] ${ex.severity === "BLOCKER" ? "bg-rose-500/20 text-rose-300" : ex.severity === "HIGH" ? "bg-[#EC691F]/20 text-[#FDBA8C]" : "bg-[#42265E] text-white"}`}>
                              {ex.severity}
                            </span>
                          </div>
                          <span className={`font-bold ${ex.adjudication_status === "OPEN" ? "text-rose-400" : "text-emerald-400"}`}>
                            {ex.adjudication_status}
                          </span>
                        </div>
                        <div className="text-xs text-zinc-300">{ex.detected_condition}</div>
                        {ex.adjudication_status === "OPEN" && !isReadOnly && (
                          <div className="space-y-2 pt-1">
                            <input value={exReason[ex.exception_id] ?? "Adjudicated per Tier-1 source hierarchy"} onChange={(e) => setExReason({ ...exReason, [ex.exception_id]: e.target.value })} className={`w-full px-3 py-1.5 rounded-lg text-xs ${inputDark}`} />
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
                                  className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-mono font-semibold"
                                >
                                  Select [Rank {cv.rank}]: {cv.value}
                                </button>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {s4Tab === "FOUR_EYES" && (
                <div className="space-y-5">
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                    <div className="au-card rounded-2xl p-5 space-y-3">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2 text-sm font-bold text-white">
                          <KeyRound className="w-4 h-4 text-[#EC691F]" /> Key 1 — Maker Additive Recompile
                        </div>
                        <span className="text-xs font-mono font-bold text-zinc-300">Active: {summary.deal.current_version}</span>
                      </div>
                      <input disabled={isReadOnly} value={regenReason} onChange={(e) => setRegenReason(e.target.value)} className={`w-full px-3 py-2 rounded-xl text-xs ${inputDark}`} />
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
                        className="w-full py-2.5 rounded-xl bg-[#42265E] hover:bg-[#57327A] border border-white/15 disabled:opacity-40 text-white font-bold text-xs"
                      >
                        Regenerate Additive Version (Preserves {summary.deal.current_version})
                      </button>
                    </div>

                    <div className="au-card rounded-2xl p-5 space-y-3">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2 text-sm font-bold text-white">
                          <Lock className="w-4 h-4 text-emerald-400" /> Key 2 — 4-Eyes Checker Sign-Off
                        </div>
                        <span className="text-xs font-mono font-bold text-emerald-400">{summary.deal.approval_status}</span>
                      </div>
                      <div className="text-[11px] font-mono text-zinc-400">
                        Maker: <strong className="text-white">{summary.deal.maker_id || "NONE"}</strong> · Current Actor: <strong className="text-[#FDBA8C]">{actorId}</strong>
                      </div>
                      <input disabled={isReadOnly} value={approveNote} onChange={(e) => setApproveNote(e.target.value)} className={`w-full px-3 py-2 rounded-xl text-xs ${inputDark}`} />
                      {["BLOCKED", "FAIL"].includes(String(summary.deal.overall_policy_status || "").toUpperCase()) ? (
                        <div className="flex flex-wrap gap-2">
                          <button
                            disabled={isReadOnly}
                            onClick={async () => {
                              try {
                                const res = await postJson(
                                  `/api/v1/deals/${dealId}/approve`,
                                  { action: "MARK_DEVIATION_REVIEW", rationale: approveNote },
                                  actorId,
                                  role
                                );
                                showToast("ok", `Marked ${res.approval_status} by ${res.checker_id}`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="flex-1 py-2.5 px-3 rounded-xl bg-amber-600 hover:bg-amber-500 disabled:opacity-40 text-white font-bold text-xs"
                          >
                            Flag for Deviation Review (Requires Rationale)
                          </button>
                          <button
                            disabled={isReadOnly}
                            onClick={async () => {
                              try {
                                const res = await postJson(
                                  `/api/v1/deals/${dealId}/approve`,
                                  { action: "RETURN_FOR_CORRECTION", rationale: approveNote },
                                  actorId,
                                  role
                                );
                                showToast("ok", `Returned to Maker (${res.approval_status})`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="py-2.5 px-3 rounded-xl bg-[#181822] hover:bg-[#222230] border border-white/15 disabled:opacity-40 text-zinc-200 font-semibold text-xs"
                          >
                            Return to Maker
                          </button>
                        </div>
                      ) : (
                        <button
                          disabled={isReadOnly}
                          onClick={async () => {
                            try {
                              const res = await postJson(
                                `/api/v1/deals/${dealId}/approve`,
                                { action: "APPROVE_WORKING", rationale: approveNote, approval_note: approveNote },
                                actorId,
                                role
                              );
                              showToast("ok", `Working Verified by ${res.checker_id} on ${res.version}`);
                              await reload();
                            } catch (e: any) {
                              showToast("err", e.message);
                            }
                          }}
                          className="w-full py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-bold text-xs"
                        >
                          Approve Working (Pending IC Decision)
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="au-card rounded-2xl p-5 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-2">
                        <GitCompare className="w-4 h-4 text-[#EC691F]" /> Version History &amp; Diff ({versionList.length})
                      </div>
                      <div className="flex items-center gap-2 text-xs font-mono">
                        <select value={diffFromVer} onChange={(e) => setDiffFromVer(e.target.value)} className={`px-2.5 py-1 rounded-lg ${inputDark}`}>
                          {versionList.map((v) => <option key={v.version} value={v.version} className="bg-[#111117]">From {v.version}</option>)}
                          {versionList.length === 0 && <option value="v1.0">From v1.0</option>}
                        </select>
                        <span className="text-[#EC691F]">→</span>
                        <select value={diffToVer} onChange={(e) => setDiffToVer(e.target.value)} className={`px-2.5 py-1 rounded-lg ${inputDark}`}>
                          {versionList.map((v) => <option key={v.version} value={v.version} className="bg-[#111117]">To {v.version}</option>)}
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
                          className="px-3 py-1 rounded-lg bg-[#EC691F] text-white font-bold"
                        >
                          Compare
                        </button>
                      </div>
                    </div>
                    {diffResult && (
                      <div className={`p-3 rounded-xl text-xs font-mono space-y-1 ${subDark}`}>
                        <div className="font-bold text-white">
                          Diff ({diffResult.from_version} → {diffResult.to_version}): {diffResult.metrics_changed.length} metric · {diffResult.exceptions_changed.length} exception delta(s)
                        </div>
                        {diffResult.metrics_changed.map((mc) => (
                          <div key={mc.metric_code}>
                            <b>{mc.metric_name}</b>: <span className="line-through text-rose-400">{mc.before ?? "NONE"}</span> → <span className="text-emerald-400 font-bold">{mc.after ?? "NONE"}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {s4Tab === "AUDIT" && (
                <div className="au-card rounded-2xl p-5 space-y-3">
                  <div className="flex items-center justify-between text-xs font-mono">
                    <span className="font-bold text-white flex items-center gap-2">
                      <FileCheck className="w-4 h-4 text-emerald-400" /> Append-Only SHA-256 Audit Ledger ({summary.audit_chain.total} Events)
                    </span>
                    <span className="text-emerald-400">Head: {summary.audit_chain.head_hash?.slice(0, 22)}…</span>
                  </div>
                  <div className="max-h-[520px] overflow-auto divide-y divide-white/[0.06] text-[11px] font-mono">
                    {summary.audit_events.map((ev) => (
                      <div key={ev.event_id} className="py-2 flex items-center justify-between gap-3">
                        <div className="truncate">
                          <span className="text-zinc-500">#{ev.seq_no}</span>{" "}
                          <span className="font-bold text-[#FDBA8C]">{ev.action}</span>{" "}
                          <span className="text-zinc-300">[{ev.actor_id} · {ev.version}]</span>{" "}
                          <span className="text-zinc-400">{ev.target_ref} → {ev.after_value}</span>
                        </div>
                        <span className="shrink-0 text-zinc-500">{ev.event_hash.slice(0, 12)}…</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* SCREEN 5: 2-COLUMN EDITORIAL IC NOTE READER */}
          {screen === 5 && (
            <div className="p-6 max-w-6xl mx-auto w-full grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
              {/* Sticky Left 10-Section Outline */}
              <div className="lg:col-span-4 au-card rounded-2xl p-4 space-y-3 lg:sticky lg:top-20">
                <div className="flex items-center justify-between border-b border-white/[0.08] pb-2.5">
                  <span className="text-xs font-bold uppercase tracking-wider text-white">IC Note Outline</span>
                  <span className="text-xs font-mono font-bold text-emerald-400">{approvedSections}/9 Approved</span>
                </div>
                <div className="space-y-1">
                  {icSections.map((sec) => (
                    <a
                      key={sec.section_id}
                      href={`#ic-sec-${sec.section_number}`}
                      onClick={() => setActiveSecNum(sec.section_number)}
                      className={`flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl text-xs transition-colors ${
                        activeSecNum === sec.section_number ? "bg-[#42265E]/60 text-white font-semibold" : "text-zinc-400 hover:bg-[#16161F] hover:text-white"
                      }`}
                    >
                      <span className="truncate">
                        {sec.section_number}. {sec.section_name}
                      </span>
                      <span
                        className={`w-2 h-2 rounded-full shrink-0 ${
                          sec.section_number === 10
                            ? "bg-[#EC691F]"
                            : sec.reviewer_status === "APPROVED"
                            ? "bg-emerald-400"
                            : "bg-zinc-600"
                        }`}
                      />
                    </a>
                  ))}
                </div>
                <div className="pt-2 border-t border-white/[0.08] flex gap-2">
                  <button
                    onClick={() =>
                      downloadAuthenticatedArtifact(dealId, "ic_note_pdf", summary.deal.current_version).catch((e) =>
                        showToast("err", e?.message || "PDF download failed")
                      )
                    }
                    className="flex-1 py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] text-white text-xs font-bold text-center cursor-pointer"
                  >
                    PDF Note
                  </button>
                  <button
                    onClick={() =>
                      downloadAuthenticatedArtifact(dealId, "ic_note", summary.deal.current_version).catch((e) =>
                        showToast("err", e?.message || "Word download failed")
                      )
                    }
                    className="flex-1 py-2 rounded-xl bg-[#16161F] hover:bg-[#222230] border border-white/10 text-zinc-200 text-xs font-semibold text-center cursor-pointer"
                  >
                    Word (.docx)
                  </button>
                </div>
              </div>

              {/* Right Editorial Memo Canvas */}
              <div className="lg:col-span-8 space-y-4">
                {icSections.map((sec) => {
                  const isBlankSec10 = sec.section_number === 10;
                  return (
                    <div key={sec.section_id} id={`ic-sec-${sec.section_number}`} className="au-card rounded-2xl p-5 space-y-3 scroll-mt-20">
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] pb-2.5">
                        <div className="text-sm font-bold text-white">{sec.section_number}. {sec.section_name}</div>
                        <div className="flex items-center gap-2">
                          <button
                            disabled={evidenceLoading}
                            onClick={() => openEvidenceTrace(`SEC-${sec.section_number}`)}
                            className="px-2 py-1 rounded-lg bg-[#1E192E] hover:bg-[#2A2242] border border-[#A78BFA]/35 text-[10px] font-mono text-zinc-200"
                          >
                            Trace 6-Hop Lineage
                          </button>
                          <span className={`px-2.5 py-0.5 rounded-md text-[10px] font-mono font-bold ${sec.reviewer_status === "APPROVED" ? "bg-emerald-500/20 text-emerald-300" : sec.reviewer_status === "NEEDS_REVISION" ? "bg-rose-500/20 text-rose-300" : "bg-[#181822] text-zinc-400"}`}>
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
                                className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold"
                              >
                                Approve
                              </button>
                              <button
                                onClick={async () => {
                                  try {
                                    await postJson(`/api/v1/deals/${dealId}/ic-sections/${sec.section_id}/review`, { reviewer_status: "NEEDS_REVISION" }, actorId, role);
                                    showToast("ok", `Section ${sec.section_number} flagged`);
                                    await reload();
                                  } catch (e: any) {
                                    showToast("err", e.message);
                                  }
                                }}
                                className="px-2.5 py-1 rounded-lg bg-[#EC691F] hover:bg-[#F97B35] text-white text-[11px] font-semibold"
                              >
                                Flag
                              </button>
                            </>
                          )}
                        </div>
                      </div>

                      {isBlankSec10 ? (
                        <div className="p-4 rounded-xl bg-[#EC691F]/10 border border-[#EC691F]/45 text-xs font-mono space-y-1.5">
                          <div className="font-bold flex items-center gap-2 text-[#FDBA8C]">
                            <AlertTriangle className="w-4 h-4 text-[#EC691F]" /> ZERO AUTO-DECISIONS GOVERNANCE GUARD
                          </div>
                          <div className="text-zinc-300">
                            Final Committee View (Bid / Do Not Bid / Defer), Approved Bid Size, Route, and 4-Eyes Sign-Off remain strictly BLANK for AU Bank Investment Committee members.
                          </div>
                        </div>
                      ) : (
                        <div className="space-y-2.5 text-xs leading-relaxed text-zinc-200">
                          {sec.verified_facts.map((vf, idx) => (
                            <div key={`e-${idx}`} className="flex items-start gap-2.5">
                              <span className="px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 font-mono text-[10px] font-bold shrink-0">EXT</span>
                              <span>{renderFactWithCitations(vf.replace(/^\[EXT[^\]]*\]\s*/, ""))}</span>
                            </div>
                          ))}
                          {sec.calculated_facts.map((cf, idx) => (
                            <div key={`c-${idx}`} className="flex items-start gap-2.5">
                              <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-mono text-[10px] font-bold shrink-0">CALC</span>
                              <span>{renderFactWithCitations(cf.replace(/^\[CALC[^\]]*\]\s*/, ""))}</span>
                            </div>
                          ))}
                          {sec.narrative_ai_synth && (
                            <div className="mt-2 p-3.5 rounded-xl bg-[#42265E]/20 border border-[#A78BFA]/30 space-y-1.5">
                              <div className="flex items-center justify-between text-[10px] font-mono">
                                <span className="px-2 py-0.5 rounded bg-[#42265E] text-[#FDBA8C] font-bold">
                                  AI-SYNTH · OLLAMA QWEN2.5-7B
                                </span>
                                <span className={sec.claim_verifier_passed ? "text-emerald-400 font-semibold" : "text-amber-300 font-semibold"}>
                                  {sec.claim_verifier_passed ? "ClaimVerifier=PASS" : "ClaimVerifier=FILTERED"}
                                </span>
                              </div>
                              <p className="text-xs text-zinc-200 leading-relaxed">
                                {renderFactWithCitations(sec.narrative_ai_synth)}
                              </p>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </main>
      </div>

      <CommandPalette
        open={paletteOpen}
        summary={summary}
        onClose={() => setPaletteOpen(false)}
        onJumpMetric={jumpToMetric}
        onOpenScreen={(s) => setScreen(s)}
        onOpenCopilot={() => setCopilotOpen(true)}
      />

      <RhpCopilotDrawer
        open={copilotOpen}
        dealId={dealId}
        issuerName={summary.deal.issuer_name}
        actorRole={role}
        appMode={summary.app_mode}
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

      {/* + NEW DEAL MODAL */}
      {showNewDeal && !isReadOnly && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="au-card rounded-2xl p-6 w-full max-w-md space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <FileText className="w-4 h-4 text-[#EC691F]" /> Create New IPO Appraisal Deal
              </div>
              <button onClick={() => setShowNewDeal(false)} className="text-zinc-400 hover:text-white"><X className="w-4 h-4" /></button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-[10px] mb-1 text-zinc-400">Deal ID</label>
                <input value={newDealId} onChange={(e) => setNewDealId(e.target.value)} placeholder="e.g. ACME-DEFENCE-2026" className={`w-full px-3 py-2 rounded-xl font-mono ${inputDark}`} />
              </div>
              <div>
                <label className="block text-[10px] mb-1 text-zinc-400">Issuer Legal Name</label>
                <input value={newIssuer} onChange={(e) => setNewIssuer(e.target.value)} placeholder="e.g. Acme Defence Systems Ltd." className={`w-full px-3 py-2 rounded-xl ${inputDark}`} />
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[10px] mb-1 text-zinc-400">As-Of Date</label>
                  <input type="date" value={newAsOf} onChange={(e) => setNewAsOf(e.target.value)} className={`w-full px-3 py-2 rounded-xl font-mono ${inputDark}`} />
                </div>
                <div>
                  <label className="block text-[10px] mb-1 text-zinc-400">IPO Profile</label>
                  <select value={newProfile} onChange={(e) => setNewProfile(e.target.value as "MAINBOARD" | "SME")} className={`w-full px-3 py-2 rounded-xl font-mono ${inputDark}`}>
                    <option value="MAINBOARD" className="bg-[#111117]">MAINBOARD</option>
                    <option value="SME" className="bg-[#111117]">SME (SEBI Reg 261)</option>
                  </select>
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setShowNewDeal(false)} className="px-3.5 py-2 rounded-xl bg-[#16161F] border border-white/10 text-xs text-zinc-300">Cancel</button>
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
                className="px-4 py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white font-bold text-xs"
              >
                Create Deal
              </button>
            </div>
          </div>
        </div>
      )}

      {evidenceGraph && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex justify-end">
          <div className="w-full max-w-xl bg-[#0D0D13] border-l border-white/15 h-full flex flex-col">
            <div className="px-5 py-4 border-b border-white/10 flex items-center justify-between bg-[#12121A]">
              <div>
                <div className="text-[10px] font-mono uppercase tracking-wider text-[#A78BFA]">
                  6-Hop Relational Evidence Graph · {evidenceGraph.version}
                </div>
                <div className="text-sm font-bold text-white">
                  Root Node: <span className="font-mono text-[#EC691F]">{evidenceGraph.root_node_id}</span>
                </div>
              </div>
              <button
                onClick={() => setEvidenceGraph(null)}
                className="p-1.5 rounded-lg bg-[#181822] hover:bg-[#222230] text-zinc-300"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-4 text-xs">
              <div className="flex flex-wrap gap-1.5">
                {evidenceGraph.hops_connected.map((h) => (
                  <span key={h} className="px-2 py-0.5 rounded bg-[#42265E] text-[10px] font-mono text-white">
                    {h}
                  </span>
                ))}
              </div>
              <div className="space-y-2">
                <div className="text-[11px] font-mono uppercase text-zinc-400">
                  Upstream Source Lineage ({evidenceGraph.upstream_lineage.length})
                </div>
                {evidenceGraph.upstream_lineage.length === 0 ? (
                  <div className="text-zinc-500 font-mono text-[11px]">No upstream edges for this root node.</div>
                ) : (
                  evidenceGraph.upstream_lineage.map((e, i) => (
                    <div key={`up-${i}`} className="p-2.5 rounded-xl bg-[#16161F] border border-white/[0.08] font-mono text-[11px]">
                      <span className="text-sky-300">{e.src_type}:{e.src_id}</span>{" "}
                      <span className="text-zinc-500">──[{e.relation}]──▶</span>{" "}
                      <span className="text-emerald-300">{e.dst_type}:{e.dst_id}</span>
                    </div>
                  ))
                )}
              </div>
              <div className="space-y-2">
                <div className="text-[11px] font-mono uppercase text-zinc-400">
                  Downstream Impact &amp; Approvals ({evidenceGraph.downstream_impact.length})
                </div>
                {evidenceGraph.downstream_impact.length === 0 ? (
                  <div className="text-zinc-500 font-mono text-[11px]">No downstream edges for this root node.</div>
                ) : (
                  evidenceGraph.downstream_impact.map((e, i) => (
                    <div key={`dn-${i}`} className="p-2.5 rounded-xl bg-[#16161F] border border-white/[0.08] font-mono text-[11px]">
                      <span className="text-emerald-300">{e.src_type}:{e.src_id}</span>{" "}
                      <span className="text-zinc-500">──[{e.relation}]──▶</span>{" "}
                      <span className="text-[#FDBA8C]">{e.dst_type}:{e.dst_id}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
