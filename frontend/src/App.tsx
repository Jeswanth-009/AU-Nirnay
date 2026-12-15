import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Download,
  Edit3,
  Eye,
  FileCheck,
  FileText,
  GitCompare,
  Lock,
  MessageSquare,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sliders,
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
  type DealListItem,
  type DealSummary,
  type LineageField,
  type MetricItem,
  type VersionDiffResponse,
} from "./api";
import { PdfSourceViewer } from "./components/PdfSourceViewer";

export default function App() {
  const [deals, setDeals] = useState<DealListItem[]>([]);
  const [dealId, setDealId] = useState<string>("TONBO-2026");
  const [summary, setSummary] = useState<DealSummary | null>(null);
  const [screen, setScreen] = useState<1 | 2 | 3 | 4 | 5>(2);
  const [role, setRole] = useState<ActorRole>("MAKER");
  const [actorId, setActorId] = useState("maker_dcm_01");
  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);

  // Screen 2 state
  const [selectedMetric, setSelectedMetric] = useState<MetricItem | null>(null);
  const [activeField, setActiveField] = useState<LineageField | null>(null);
  const [commentText, setCommentText] = useState("");
  const [overrideTarget, setOverrideTarget] = useState<LineageField | null>(null);
  const [overrideVal, setOverrideVal] = useState("");
  const [overrideReason, setOverrideReason] = useState("");

  // Screen 1 state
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

  // Screen 3 & 4 state
  const [ocrValues, setOcrValues] = useState<Record<string, string>>({});
  const [ocrReasons, setOcrReasons] = useState<Record<string, string>>({});
  const [exReason, setExReason] = useState<Record<string, string>>({});
  const [regenReason, setRegenReason] = useState("Applied reviewer overrides and recompiled verified workbook & IC Note");
  const [approveNote, setApproveNote] = useState("4-Eyes Checker verification complete; all parity and audit gates confirmed.");

  // P-19 Version Diff state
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
    if (role === "MAKER") setActorId("maker_dcm_01");
    else if (role === "CHECKER") setActorId("checker_dcm_02");
    else setActorId("auditor_ro_01");
    setOverrideTarget(null);
    (async () => {
      try {
        const list = await fetchDeals();
        setDeals(list);
        const target = list.some((d) => d.deal_id === dealId) ? dealId : (list[0]?.deal_id || dealId);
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
  }, [dealId, role]);

  useEffect(() => {
    if (screen !== 2 || !summary || summary.metrics.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "j" || e.key === "k") {
        const idx = summary.metrics.findIndex((m) => m.metric_code === selectedMetric?.metric_code);
        const nextIdx =
          e.key === "j"
            ? Math.min(summary.metrics.length - 1, idx + 1)
            : Math.max(0, idx - 1);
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
      <div className="min-h-screen bg-[#0B0F19] text-slate-200 flex items-center justify-center font-mono text-sm">
        Loading AU Nirnay Workbench ({dealId}) from {API_BASE}...
      </div>
    );
  }

  const dealProfile = summary.deal.profile || "MAINBOARD";
  const openExceptionsCount = summary.exceptions.filter((e) => e.adjudication_status === "OPEN").length;
  const openOcrCount = summary.ocr_items.filter((o) => o.validation_status === "NEEDS_REVIEW").length;
  const icSections = summary.ic_sections || [];
  const approvedSections = icSections.filter((s) => s.reviewer_status === "APPROVED").length;
  const versionList = summary.versions || [];

  return (
    <div className="min-h-screen bg-[#0B0F19] text-slate-100 flex flex-col">
      {/* Top Institutional Header Bar */}
      <header className="px-4 py-2.5 bg-[#0F172A] border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded bg-amber-500/20 border border-amber-500/50 flex items-center justify-center text-amber-400 font-bold text-xs">
              AU
            </div>
            <div>
              <div className="text-sm font-bold tracking-wide text-white leading-tight">AU NIRNAY</div>
              <div className="text-[10px] font-mono text-slate-400">IPO Appraisal Workbench</div>
            </div>
          </div>

          <span className="text-slate-700">|</span>

          <select
            value={dealId}
            onChange={(e) => {
              setSelectedMetric(null);
              setActiveField(null);
              setOverrideTarget(null);
              setDiffResult(null);
              setDealId(e.target.value);
            }}
            className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-xs font-mono text-slate-100 max-w-[230px]"
          >
            {deals.map((d) => (
              <option key={d.deal_id} value={d.deal_id}>
                {d.deal_id} — {d.issuer_name}
              </option>
            ))}
          </select>

          <button
            disabled={isReadOnly}
            onClick={() => setShowNewDeal(true)}
            className="flex items-center gap-1 px-2 py-1 rounded bg-amber-500/15 hover:bg-amber-500/25 disabled:opacity-40 border border-amber-500/40 text-amber-300 text-xs font-medium"
          >
            <Plus className="w-3.5 h-3.5" /> New Deal
          </button>

          <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-amber-300 text-[11px] font-mono">
            {summary.deal.current_version}
          </span>
          <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/40 text-indigo-300 text-[11px] font-mono">
            {dealProfile}
          </span>
          <span
            className={`px-2 py-0.5 rounded text-[11px] font-mono font-bold border ${
              summary.deal.overall_policy_status === "PASS"
                ? "bg-emerald-950/70 border-emerald-500/40 text-emerald-300"
                : "bg-rose-950/70 border-rose-500/40 text-rose-300"
            }`}
          >
            POLICY: {summary.deal.overall_policy_status}
          </span>
          <span className="px-2 py-0.5 rounded bg-emerald-950/60 border border-emerald-500/30 text-emerald-300 text-[11px] font-mono">
            PARITY: {summary.parity_summary.passed}/{summary.parity_summary.total}
          </span>
          {summary.app_mode === "SANDBOX" && (
            <span className="px-2 py-0.5 rounded bg-amber-950/80 border border-amber-500/60 text-amber-300 text-[10px] font-mono font-bold">
              PUBLIC SANDBOX (NO RESTRICTED DATA)
            </span>
          )}
          {Boolean(summary.deal.stale_watermark) && (
            <span className="px-2 py-0.5 rounded bg-rose-950 border border-rose-500 text-rose-200 text-[10px] font-mono font-bold">
              STALE WATERMARK
            </span>
          )}
        </div>

        {/* Role Selector (incl. AUDITOR_READONLY) + Deliverables */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs font-mono">
            <span className="text-slate-400">Role:</span>
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as ActorRole)}
              className="bg-transparent text-amber-300 outline-none"
            >
              <option value="MAKER" className="bg-slate-900">MAKER (maker_dcm_01)</option>
              <option value="CHECKER" className="bg-slate-900">CHECKER (checker_dcm_02)</option>
              <option value="AUDITOR_READONLY" className="bg-slate-900">AUDITOR_READONLY (auditor_ro_01)</option>
            </select>
          </div>

          <a
            href={`${API_BASE}/api/v1/deals/${dealId}/download/excel`}
            className="flex items-center gap-1 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium"
          >
            <Download className="w-3.5 h-3.5 text-emerald-400" /> Excel
          </a>
          <a
            href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note`}
            className="flex items-center gap-1 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium"
          >
            <Download className="w-3.5 h-3.5 text-indigo-300" /> IC (.docx)
          </a>
          <a
            href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note_pdf`}
            className="flex items-center gap-1 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium text-sky-300"
          >
            <Download className="w-3.5 h-3.5" /> IC (.pdf)
          </a>
          <a
            href={`${API_BASE}/api/v1/deals/${dealId}/download/exceptions`}
            className="flex items-center gap-1 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium text-amber-300"
          >
            <Download className="w-3.5 h-3.5" /> Exceptions
          </a>
          <a
            href={`${API_BASE}/api/v1/deals/${dealId}/download/audit_csv`}
            className="flex items-center gap-1 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium text-slate-300"
          >
            <Download className="w-3.5 h-3.5" /> Audit CSV
          </a>
        </div>
      </header>

      {/* P-20 Read-Only & Confidentiality Guard Banner */}
      {isReadOnly && (
        <div className="px-4 py-1.5 bg-indigo-950/90 border-b border-indigo-500/40 text-indigo-200 text-xs font-mono flex items-center justify-between">
          <span className="flex items-center gap-2">
            <Eye className="w-3.5 h-3.5 text-indigo-300" />
            AUDITOR_READONLY MODE ACTIVE — All mutating controls disabled (HTTP 403 enforced); RESTRICTED documents &amp; internal CME balances redacted.
          </span>
          <span className="text-indigo-300">Audit Chain Verifiable</span>
        </div>
      )}

      {/* 5-Screen Navigation Tabs */}
      <nav className="px-4 bg-[#111827] border-b border-slate-800 flex flex-wrap items-center justify-between">
        <div className="flex flex-wrap items-center gap-1">
          {[
            { id: 1 as const, label: `1. Intake & Pipeline (${summary.documents.length})` },
            { id: 2 as const, label: `2. Metrics & PDF Lineage (${summary.metrics.length})` },
            { id: 3 as const, label: `3. OCR Crops (${openOcrCount} open)` },
            { id: 4 as const, label: `4. Policy, Diff & 4-Eyes (${openExceptionsCount} open)` },
            { id: 5 as const, label: `5. IC Note Preview (${approvedSections}/9 signed)` },
          ].map((tab) => (
            <button
              key={tab.id}
              onClick={() => setScreen(tab.id)}
              className={`px-3 py-2.5 text-xs font-semibold border-b-2 transition-colors ${
                screen === tab.id
                  ? "border-amber-400 text-amber-300 bg-slate-900/60"
                  : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-3 text-[11px] font-mono">
          {pendingOverrides.length > 0 && !isReadOnly && (
            <button
              onClick={() => setScreen(4)}
              className="px-2.5 py-1 rounded bg-amber-500/20 border border-amber-500/50 text-amber-300 font-semibold animate-pulse"
            >
              {pendingOverrides.length} Pending Override(s) — Regenerate on Screen 4
            </button>
          )}
          <span className={summary.audit_chain.intact ? "text-emerald-400" : "text-rose-400"}>
            SHA-256 Chain: {summary.audit_chain.intact ? `INTACT (${summary.audit_chain.total})` : "TAMPERED"}
          </span>
        </div>
      </nav>

      {/* Toast Notification */}
      {toast && (
        <div
          className={`mx-4 mt-3 px-4 py-2 rounded border text-xs font-mono flex items-center justify-between ${
            toast.kind === "ok"
              ? "bg-emerald-950/80 border-emerald-500/50 text-emerald-200"
              : "bg-rose-950/80 border-rose-500/50 text-rose-200"
          }`}
        >
          <span>{toast.msg}</span>
          <button onClick={() => setToast(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* =================================================================== */}
      {/* SCREEN 1: DEAL INTAKE, PIPELINE RUNNER, PROFILE & BID SIMULATOR     */}
      {/* =================================================================== */}
      {screen === 1 && (
        <div className="p-5 max-w-7xl mx-auto w-full space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-3">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <Upload className="w-4 h-4 text-amber-400" /> Ingest Filing / Policy / CME
              </div>
              <input
                type="file"
                disabled={isReadOnly}
                onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                className="w-full text-xs text-slate-300 disabled:opacity-40 file:mr-2 file:py-1 file:px-2.5 file:rounded file:border-0 file:bg-slate-800 file:text-amber-300"
              />
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div>
                  <label className="block text-[10px] text-slate-400 mb-1">Doc Type</label>
                  <select
                    disabled={isReadOnly}
                    value={uploadType}
                    onChange={(e) => setUploadType(e.target.value)}
                    className="w-full px-2 py-1.5 rounded bg-slate-950 border border-slate-700"
                  >
                    <option value="AUTO">AUTO DETECT</option>
                    <option value="RHP">RHP</option>
                    <option value="DRHP">DRHP</option>
                    <option value="ANCHOR_LETTER">ANCHOR_LETTER</option>
                    <option value="PRICE_BAND_AD">PRICE_BAND_AD</option>
                    <option value="CME_SUMMARY">CME_SUMMARY (CSV/XLSX/PDF)</option>
                    <option value="RATING_RATIONALE">RATING_RATIONALE</option>
                    <option value="INVESTMENT_POLICY">INVESTMENT_POLICY</option>
                    <option value="PUBLIC_SNAPSHOT">PUBLIC_SNAPSHOT (CSV/XLSX)</option>
                    <option value="SAMPLE_NOTE">SAMPLE_NOTE (Ref Only)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] text-slate-400 mb-1">Confidentiality</label>
                  <select
                    disabled={isReadOnly}
                    value={uploadConf}
                    onChange={(e) => setUploadConf(e.target.value)}
                    className="w-full px-2 py-1.5 rounded bg-slate-950 border border-slate-700"
                  >
                    <option value="PUBLIC">PUBLIC</option>
                    <option value="INTERNAL">INTERNAL</option>
                    <option value="RESTRICTED" disabled={summary.app_mode === "SANDBOX"}>
                      {summary.app_mode === "SANDBOX" ? "RESTRICTED (Blocked in Sandbox)" : "RESTRICTED"}
                    </option>
                  </select>
                </div>
              </div>
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">
                  Retrieval Timestamp (ISO UTC — optional, for 24h Snapshot TTL)
                </label>
                <input
                  disabled={isReadOnly}
                  value={uploadTs}
                  onChange={(e) => setUploadTs(e.target.value)}
                  placeholder="e.g. 2026-12-10T10:00:00Z"
                  className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-xs font-mono"
                />
              </div>
              <button
                disabled={isReadOnly || !uploadFile}
                onClick={async () => {
                  if (!uploadFile) return;
                  try {
                    const res = await uploadDocument(dealId, uploadFile, uploadType, uploadConf, uploadTs, actorId, role);
                    showToast("ok", `Ingested ${res.file_name} as ${res.detected_type} (${res.extracted_count} fields). Run Pipeline to update outputs.`);
                    setUploadFile(null);
                    await reload();
                  } catch (e: any) {
                    showToast("err", e.message);
                  }
                }}
                className="w-full py-2 rounded bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-bold text-xs"
              >
                Upload &amp; Extract Document
              </button>
            </div>

            <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 flex flex-col justify-between space-y-3">
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-sm font-bold text-white">
                    <Play className="w-4 h-4 text-emerald-400" /> Run Full Appraisal Pipeline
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
                            showToast("ok", `Switched ${dealId} profile to ${prof}`);
                            await reload();
                          } catch (e: any) {
                            showToast("err", e.message);
                          }
                        }}
                        className={`px-2 py-0.5 rounded border disabled:opacity-50 ${
                          dealProfile === prof
                            ? "bg-indigo-600 border-indigo-400 text-white"
                            : "bg-slate-900 border-slate-700 text-slate-400"
                        }`}
                      >
                        {prof}
                      </button>
                    ))}
                  </div>
                </div>
                <p className="text-xs text-slate-400">
                  Compiles SQLite extractions into the 8-tab Excel workbook, runs Headless LibreOffice parity,
                  evaluates Policy YAML + CME, builds the Exception Report, renders charts, and exports Word + PDF IC Notes.
                </p>
                <div className="space-y-1.5 text-xs text-slate-300">
                  <label className="flex items-center gap-2">
                    <input disabled={isReadOnly} type="checkbox" checked={pipelineUseLlm} onChange={(e) => setPipelineUseLlm(e.target.checked)} />
                    Use Local Ollama <span className="font-mono text-amber-300">qwen2.5:7b</span> synthesis
                  </label>
                  <label className="flex items-center gap-2">
                    <input disabled={isReadOnly} type="checkbox" checked={pipelineReingest} onChange={(e) => setPipelineReingest(e.target.checked)} />
                    Re-parse all ingested PDFs on disk before compiling
                  </label>
                </div>
                {lastPipelineMsg && (
                  <div className="p-2 rounded bg-emerald-950/50 border border-emerald-500/30 text-[11px] font-mono text-emerald-300">
                    {lastPipelineMsg}
                  </div>
                )}
              </div>

              <button
                disabled={isReadOnly || pipelineRunning || summary.documents.length === 0}
                onClick={async () => {
                  setPipelineRunning(true);
                  setLastPipelineMsg("Compiling Phase 2 (Decimal + LibreOffice Parity) -> Phase 3 (Charts + Word/PDF IC Note)...");
                  try {
                    const res = await postJson(
                      `/api/v1/deals/${dealId}/run-pipeline`,
                      { use_llm: pipelineUseLlm, reingest_docs: pipelineReingest },
                      actorId,
                      role
                    );
                    const msg = `Completed in ${res.timings.total_sec}s | Parity ${res.parity} | Policy: ${res.overall_policy} | Charts: ${res.charts.length} | PDF: ${res.pdf_ready ? "READY" : "SKIPPED"}`;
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
                className="w-full py-2 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-bold text-xs flex items-center justify-center gap-1.5"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${pipelineRunning ? "animate-spin" : ""}`} />
                {pipelineRunning ? "Compiling Appraisal Artifacts..." : `Run Full Appraisal Pipeline (${summary.deal.current_version})`}
              </button>
            </div>

            <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 flex flex-col justify-between space-y-3">
              <div className="space-y-2.5">
                <div className="flex items-center gap-2 text-sm font-bold text-white">
                  <Sliders className="w-4 h-4 text-sky-400" /> Live Bid &amp; RBI SFB CME Simulator
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div>
                    <label className="block text-[10px] text-slate-400 mb-1">Proposed Bid (INR Cr)</label>
                    <input
                      disabled={isReadOnly}
                      type="number"
                      step="0.5"
                      value={bidCr}
                      onChange={(e) => setBidCr(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] text-slate-400 mb-1">Bid Price (blank = Cap)</label>
                    <input
                      disabled={isReadOnly}
                      type="number"
                      value={bidPrice}
                      onChange={(e) => setBidPrice(e.target.value)}
                      placeholder="Cap price"
                      className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono"
                    />
                  </div>
                </div>
                <div className="text-xs">
                  <label className="block text-[10px] text-slate-400 mb-1">Bidding Route</label>
                  <select
                    disabled={isReadOnly}
                    value={bidRoute}
                    onChange={(e) => setBidRoute(e.target.value as "QIB_NON_ANCHOR" | "ANCHOR")}
                    className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono"
                  >
                    <option value="QIB_NON_ANCHOR">QIB Non-Anchor (No SEBI Lock-In)</option>
                    <option value="ANCHOR">Anchor Investor (30d/90d SEBI Lock-In)</option>
                  </select>
                </div>
                <label className="flex items-center gap-2 text-xs text-slate-300">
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
                      {
                        proposed_bid_cr: parseFloat(bidCr) || 25,
                        bid_price: bidPrice ? parseFloat(bidPrice) : null,
                        bid_route: bidRoute,
                        stop_loss_waiver: slWaiver,
                      },
                      actorId,
                      role
                    );
                    showToast("ok", `Bid simulated (${bidCr} Cr, ${bidRoute}) -> Policy: ${res.overall_policy} | Parity: ${res.parity}`);
                    await reload();
                  } catch (e: any) {
                    showToast("err", e.message);
                  }
                }}
                className="w-full py-2 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white font-bold text-xs"
              >
                Simulate Bid &amp; Re-Evaluate Limits
              </button>
            </div>
          </div>

          <div className="bg-[#111827] border border-slate-800 rounded-lg overflow-hidden">
            <div className="px-4 py-2.5 border-b border-slate-800 flex items-center justify-between">
              <div className="text-xs font-bold uppercase tracking-wider text-slate-300">
                Ingested Source Register — {summary.deal.issuer_name} ({summary.documents.length} files)
              </div>
              <div className="text-[11px] font-mono text-slate-400">As-Of Date: {summary.deal.as_of_date}</div>
            </div>
            <table className="w-full text-xs">
              <thead className="bg-slate-900/90 text-slate-400 font-mono text-[11px]">
                <tr>
                  <th className="text-left px-3 py-2">Doc ID</th>
                  <th className="text-left px-3 py-2">File Name</th>
                  <th className="text-left px-3 py-2">Type</th>
                  <th className="text-left px-3 py-2">Filing Date</th>
                  <th className="text-left px-3 py-2">Primary?</th>
                  <th className="text-left px-3 py-2">License / Conf</th>
                  <th className="text-left px-3 py-2">Freshness</th>
                  <th className="text-left px-3 py-2">SHA-256</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono">
                {summary.documents.map((d) => (
                  <tr key={d.doc_id} className="hover:bg-slate-900/40">
                    <td className="px-3 py-2 text-amber-300">{d.doc_id}</td>
                    <td className={`px-3 py-2 font-sans ${d.redacted ? "text-rose-300 italic" : "text-slate-100"}`}>{d.file_name}</td>
                    <td className="px-3 py-2">
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">{d.detected_type}</span>
                    </td>
                    <td className="px-3 py-2 text-slate-300">{d.filing_date}</td>
                    <td className="px-3 py-2">
                      {d.primary_evidence_allowed ? <span className="text-emerald-400">YES</span> : <span className="text-rose-400">BLOCKED (REF)</span>}
                    </td>
                    <td className="px-3 py-2 text-slate-400">
                      {d.confidentiality} / {d.license_flag || "STANDARD"}
                    </td>
                    <td className="px-3 py-2">
                      {d.stale_24h ? (
                        <span className="px-1.5 py-0.5 rounded bg-rose-950 text-rose-300 border border-rose-500/40">
                          STALE (&gt;24h TTL)
                        </span>
                      ) : (
                        <span className="text-emerald-400">FRESH</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-500">{String(d.sha256_checksum || "").slice(0, 12)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* SCREEN 2: METRICS, PDF BBOX LINEAGE, DIRECT OVERRIDES & COMMENTS    */}
      {/* =================================================================== */}
      {screen === 2 && (
        <div className="flex-1 grid grid-cols-12 min-h-0" style={{ height: "calc(100vh - 96px)" }}>
          <div className="col-span-5 border-r border-slate-800 flex flex-col min-h-0 bg-[#0D1320]">
            <div className="px-3 py-2 bg-[#111827] border-b border-slate-800 flex items-center justify-between text-[11px] font-mono">
              <span className="text-slate-300 font-semibold">Verified Metrics &amp; Guard Tests (Press J / K)</span>
              <span className="text-emerald-400">Parity {summary.parity_summary.passed}/{summary.parity_summary.total}</span>
            </div>

            <div className="flex-1 overflow-auto divide-y divide-slate-800/70">
              {summary.metrics.map((m) => {
                const isSel = selectedMetric?.metric_code === m.metric_code;
                return (
                  <button
                    key={m.metric_id}
                    onClick={() => {
                      setSelectedMetric(m);
                      setActiveField(m.lineage_fields[0] || null);
                      setOverrideTarget(null);
                    }}
                    className={`w-full text-left px-3 py-2 transition-colors flex items-center justify-between gap-2 ${
                      isSel ? "bg-amber-500/10 border-l-2 border-amber-400" : "hover:bg-slate-900/60"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] font-mono text-amber-300 font-bold">{m.metric_code}</span>
                        <span className="text-xs text-slate-100 truncate">{m.metric_name}</span>
                      </div>
                      <div className="text-[10px] font-mono text-slate-400 truncate mt-0.5">{m.lineage_note}</div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="text-xs font-mono font-bold text-white">{m.display_value}</div>
                      <div className={`text-[10px] font-mono ${m.exception_status === "OK" ? "text-emerald-400" : m.exception_status === "MISSING_INPUT" ? "text-rose-400" : "text-amber-300"}`}>
                        {m.exception_status}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            {selectedMetric && (
              <div className="border-t border-slate-800 bg-[#111827] p-3 space-y-2.5 max-h-[48%] overflow-auto">
                <div className="flex items-center justify-between">
                  <div className="text-xs font-bold text-amber-300 font-mono">
                    {selectedMetric.metric_code} — {selectedMetric.excel_cell} ({selectedMetric.sheet_target})
                  </div>
                  <span className="text-[10px] font-mono text-slate-400">Δ = {selectedMetric.parity_delta}</span>
                </div>

                <div className="p-2 rounded bg-slate-950 border border-slate-800 text-[10px] font-mono text-sky-300 break-all">
                  {selectedMetric.formula_excel}
                </div>

                <div className="space-y-1.5">
                  <div className="text-[10px] font-mono uppercase text-slate-400">
                    Source PDF Lineage {isReadOnly ? "(Read-Only)" : "(Click to jump PDF | Edit to override)"}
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
                          className={`inline-flex items-center rounded border text-[11px] font-mono ${
                            active ? "bg-amber-500/20 border-amber-400 text-amber-200" : "bg-slate-900 border-slate-700 text-slate-300"
                          }`}
                        >
                          <button onClick={() => setActiveField(lf)} className="px-2 py-1 hover:text-white">
                            {lf.field_name} ({lf.period}): <span className="font-bold text-white">{lf.raw_value}</span>{" "}
                            <span className="text-slate-400">p.{lf.printed_page || lf.pdf_page}</span>
                            {matchingOv && <span className="ml-1 text-emerald-300">→ {matchingOv.override_value}</span>}
                          </button>
                          {!isReadOnly && (
                            <button
                              title="Override value for next version (preserves raw source)"
                              onClick={() => {
                                setOverrideTarget(lf);
                                setOverrideVal(matchingOv ? matchingOv.override_value : lf.raw_value);
                                setOverrideReason("");
                              }}
                              className="px-1.5 py-1 border-l border-slate-700 hover:bg-amber-500/30 text-amber-300"
                            >
                              <Edit3 className="w-3 h-3" />
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>

                {overrideTarget && !isReadOnly && (
                  <div className="p-2.5 rounded bg-amber-950/30 border border-amber-500/50 space-y-2 text-xs">
                    <div className="flex items-center justify-between font-mono">
                      <span className="text-amber-300 font-bold">Override {overrideTarget.field_name} ({overrideTarget.period})</span>
                      <button onClick={() => setOverrideTarget(null)} className="text-slate-400 hover:text-white"><X className="w-3.5 h-3.5" /></button>
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-[11px] font-mono">
                      <div className="p-1.5 rounded bg-slate-950 border border-slate-800">
                        <div className="text-slate-500">Original (Preserved)</div>
                        <div className="text-slate-200 font-bold">{overrideTarget.raw_value} {overrideTarget.unit}</div>
                      </div>
                      <div>
                        <div className="text-amber-300 mb-0.5">Revised Value ({overrideTarget.unit})</div>
                        <input value={overrideVal} onChange={(e) => setOverrideVal(e.target.value)} className="w-full px-2 py-1 rounded bg-slate-950 border border-amber-500/50 text-white" />
                      </div>
                    </div>
                    <input value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} placeholder="Mandatory rationale..." className="w-full px-2 py-1.5 rounded bg-slate-950 border border-slate-700 text-xs" />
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
                          showToast("ok", `Override ${res.override_id} queued for ${res.applies_to_version}. Click Regenerate on Screen 4.`);
                          setOverrideTarget(null);
                          await reload();
                        } catch (e: any) {
                          showToast("err", e.message);
                        }
                      }}
                      className="w-full py-1.5 rounded bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-bold text-xs"
                    >
                      Save Immutable Override
                    </button>
                  </div>
                )}

                <div className="space-y-1.5 pt-1 border-t border-slate-800">
                  <div className="flex items-center gap-1.5 text-[10px] font-mono uppercase text-slate-400">
                    <MessageSquare className="w-3 h-3 text-sky-400" /> Threaded Reviewer Notes ({metricComments.length})
                  </div>
                  {!isReadOnly && (
                    <div className="flex gap-1.5">
                      <input
                        value={commentText}
                        onChange={(e) => setCommentText(e.target.value)}
                        placeholder={`Add note on ${selectedMetric.metric_code}...`}
                        className="flex-1 px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-xs"
                      />
                      <button
                        disabled={!commentText.trim()}
                        onClick={async () => {
                          try {
                            await postJson(`/api/v1/deals/${dealId}/comments`, { target_type: "METRIC", target_id: selectedMetric.metric_code, body: commentText.trim() }, actorId, role);
                            setCommentText("");
                            showToast("ok", `Logged comment on ${selectedMetric.metric_code}`);
                            await reload();
                          } catch (e: any) {
                            showToast("err", e.message);
                          }
                        }}
                        className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white text-xs font-semibold"
                      >
                        Post
                      </button>
                    </div>
                  )}
                  {metricComments.length > 0 && (
                    <div className="space-y-1.5 max-h-28 overflow-auto">
                      {metricComments.map((cm) => (
                        <div key={cm.comment_id} className="p-2 rounded bg-slate-950 border border-slate-800 text-xs">
                          <div className="flex items-center justify-between text-[10px] font-mono text-slate-400 mb-0.5">
                            <span>
                              <span className="text-amber-300 font-bold">{cm.author_id}</span>{" "}
                              <span className="px-1 rounded bg-slate-800 text-sky-300">{cm.author_role}</span>
                            </span>
                            <span>{cm.created_at.slice(0, 19).replace("T", " ")} UTC</span>
                          </div>
                          <div className="text-slate-200">{cm.body}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="col-span-7 min-h-0">
            <PdfSourceViewer field={activeField} />
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* SCREEN 3: SCANNED OCR & LOW-CONFIDENCE RHP TABLE CROPS              */}
      {/* =================================================================== */}
      {screen === 3 && (
        <div className="p-5 max-w-6xl mx-auto w-full space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-white">OCR &amp; Dual-Parser Verification Queue</h2>
              <p className="text-xs text-slate-400">
                Confirm or override scanned Policy clauses and uncertain RHP table rows against cropped PNG snippets.
              </p>
            </div>
            <span className="text-xs font-mono text-amber-300">{summary.ocr_items.length} item(s)</span>
          </div>

          {summary.ocr_items.map((it) => (
            <div key={it.item_id} className="bg-[#111827] border border-slate-800 rounded-lg p-4 grid grid-cols-12 gap-4">
              <div className="col-span-7 space-y-2">
                <div className="flex items-center justify-between text-xs font-mono">
                  <span className="text-amber-300 font-bold">{it.item_id} — {it.clause_anchor}</span>
                  <span className="text-slate-400">{it.source_file} (p.{it.pdf_page})</span>
                </div>
                <div className="bg-white rounded p-2 border border-slate-700">
                  <img src={`${API_BASE}/api/v1/crops/${it.crop_png_path}`} alt={it.clause_anchor} className="max-h-40 object-contain mx-auto" />
                </div>
                <div className="text-xs text-slate-300 font-mono bg-slate-950 p-2 rounded border border-slate-800">
                  {it.extracted_text}
                </div>
              </div>

              <div className="col-span-5 flex flex-col justify-between space-y-2 text-xs font-mono">
                <div className="p-3 rounded bg-slate-950 border border-slate-800 space-y-1">
                  <div>
                    S_OCR: <span className="text-amber-300">{it.s_ocr}</span> | S_Agree:{" "}
                    <span className="text-amber-300">{it.s_agree}</span> | Conf:{" "}
                    <span className="text-rose-300 font-bold">{it.confidence}</span>
                  </div>
                  <div>
                    Status:{" "}
                    <span className={it.validation_status === "HUMAN_VERIFIED" ? "text-emerald-400" : "text-amber-300"}>
                      {it.validation_status}
                    </span>
                  </div>
                </div>
                <div>
                  <label className="block text-[10px] text-slate-400 mb-1">Confirmed / Corrected Value</label>
                  <input
                    disabled={isReadOnly}
                    value={ocrValues[it.item_id] ?? it.extracted_value}
                    onChange={(e) => setOcrValues({ ...ocrValues, [it.item_id]: e.target.value })}
                    className="w-full px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-xs text-emerald-300 disabled:opacity-50"
                  />
                </div>
                <input
                  disabled={isReadOnly}
                  value={ocrReasons[it.item_id] ?? "Verified visually against cropped PDF snippet"}
                  onChange={(e) => setOcrReasons({ ...ocrReasons, [it.item_id]: e.target.value })}
                  className="px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-xs disabled:opacity-50"
                  placeholder="Mandatory verification rationale..."
                />
                <div className="flex gap-2">
                  <button
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        const val = ocrValues[it.item_id] ?? it.extracted_value;
                        await postJson(
                          `/api/v1/ocr/${it.item_id}/verify`,
                          { confirmed_value: val, clause_anchor: it.clause_anchor, reason: ocrReasons[it.item_id] || "Verified", action: "CONFIRM" },
                          actorId,
                          role
                        );
                        showToast("ok", `Confirmed ${it.item_id} (${val})`);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="flex-1 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-semibold"
                  >
                    Confirm
                  </button>
                  <button
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        const val = ocrValues[it.item_id] ?? it.extracted_value;
                        await postJson(
                          `/api/v1/ocr/${it.item_id}/verify`,
                          { confirmed_value: val, clause_anchor: it.clause_anchor, reason: ocrReasons[it.item_id] || "Corrected", action: "REJECT" },
                          actorId,
                          role
                        );
                        showToast("ok", `Overrode ${it.item_id} -> ${val}`);
                        await reload();
                      } catch (e: any) {
                        showToast("err", e.message);
                      }
                    }}
                    className="flex-1 py-1.5 rounded bg-amber-600 hover:bg-amber-500 disabled:opacity-40 text-slate-950 font-semibold"
                  >
                    Override Value
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* =================================================================== */}
      {/* SCREEN 4: POLICY, EXCEPTIONS, VERSION HISTORY/DIFF & 4-EYES GATE    */}
      {/* =================================================================== */}
      {screen === 4 && (
        <div className="p-5 max-w-7xl mx-auto w-full space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-bold text-white">
                  <RefreshCw className="w-4 h-4 text-amber-400" /> Additive Recompilation (Next Minor Version)
                </div>
                <span className="text-xs font-mono text-amber-300">Current: {summary.deal.current_version}</span>
              </div>
              <input
                disabled={isReadOnly}
                value={regenReason}
                onChange={(e) => setRegenReason(e.target.value)}
                className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700 text-xs disabled:opacity-50"
              />
              <button
                disabled={isReadOnly}
                onClick={async () => {
                  try {
                    const res = await postJson(`/api/v1/deals/${dealId}/regenerate`, { reason: regenReason, use_llm: false }, actorId, role);
                    showToast("ok", `Recompiled ${res.previous_version} -> ${res.new_version} | Parity ${res.parity} | Policy: ${res.overall_policy}`);
                    setDiffResult(res.diff);
                    await reload();
                  } catch (e: any) {
                    showToast("err", e.message);
                  }
                }}
                className="w-full py-2 rounded bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-bold text-xs"
              >
                Regenerate Additive Version (Decimal + LibreOffice Parity + Word/PDF)
              </button>
            </div>

            <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-bold text-white">
                  <Lock className="w-4 h-4 text-emerald-400" /> 4-Eyes Checker Approval Gate
                </div>
                <span className="text-xs font-mono text-slate-400">
                  Status: <span className="text-emerald-300">{summary.deal.approval_status}</span>
                </span>
              </div>
              <div className="text-[11px] font-mono text-slate-400">
                Maker: <span className="text-slate-200">{summary.deal.maker_id || "NONE"}</span> | Active Actor:{" "}
                <span className="text-amber-300">{actorId} ({role})</span>
              </div>
              <input
                disabled={isReadOnly}
                value={approveNote}
                onChange={(e) => setApproveNote(e.target.value)}
                className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700 text-xs disabled:opacity-50"
              />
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
                className="w-full py-2 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-bold text-xs"
              >
                Checker Sign-Off &amp; Lock Version
              </button>
            </div>
          </div>

          {/* Policy Table */}
          <div className="bg-[#111827] border border-slate-800 rounded-lg overflow-hidden">
            <div className="px-4 py-2.5 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-200">
                <ShieldCheck className="w-4 h-4 text-emerald-400" /> Policy-as-Code &amp; RBI SFB CME Evaluation ({dealProfile})
              </div>
              <span className="text-xs font-mono text-slate-400">
                Bid: INR {summary.deal.proposed_bid_cr || "25.00"} Cr | Route: {summary.deal.bid_route || "QIB_NON_ANCHOR"}
              </span>
            </div>
            <table className="w-full text-xs">
              <thead className="bg-slate-900/90 text-slate-400 font-mono text-[11px]">
                <tr>
                  <th className="text-left px-3 py-2">Rule</th>
                  <th className="text-left px-3 py-2">Check</th>
                  <th className="text-left px-3 py-2">Clause</th>
                  <th className="text-left px-3 py-2">Threshold</th>
                  <th className="text-left px-3 py-2">Actual</th>
                  <th className="text-left px-3 py-2">Headroom</th>
                  <th className="text-left px-3 py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono">
                {summary.compliance.map((c) => (
                  <tr key={c.test_id} className="hover:bg-slate-900/40">
                    <td className="px-3 py-2 text-amber-300 font-bold">{c.rule_id}</td>
                    <td className="px-3 py-2 font-sans text-slate-100">{c.rule_name}</td>
                    <td className="px-3 py-2 text-slate-400">{c.policy_clause}</td>
                    <td className="px-3 py-2 text-slate-300">{c.threshold_expr}</td>
                    <td className={`px-3 py-2 ${String(c.actual_value).includes("REDACTED") ? "text-indigo-300 italic" : "text-white"}`}>{c.actual_value}</td>
                    <td className="px-3 py-2 text-sky-300">{c.headroom_value}</td>
                    <td className="px-3 py-2">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                          String(c.status).startsWith("PASS")
                            ? "bg-emerald-950 text-emerald-300 border border-emerald-500/40"
                            : c.status === "FAIL" || c.status === "BLOCKED"
                            ? "bg-rose-950 text-rose-300 border border-rose-500/40"
                            : "bg-amber-950 text-amber-300 border border-amber-500/40"
                        }`}
                      >
                        {c.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* P-19: Version History & Side-by-Side Diff Viewer */}
          <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-200">
                <GitCompare className="w-4 h-4 text-sky-400" /> Version History &amp; Additive Diff Viewer ({versionList.length} snapshot(s))
              </div>
              <div className="flex items-center gap-2 text-xs font-mono">
                <select value={diffFromVer} onChange={(e) => setDiffFromVer(e.target.value)} className="px-2 py-1 rounded bg-slate-950 border border-slate-700">
                  {versionList.map((v) => <option key={v.version} value={v.version}>From: {v.version}</option>)}
                  {versionList.length === 0 && <option value="v1.0">From: v1.0</option>}
                </select>
                <span className="text-slate-500">→</span>
                <select value={diffToVer} onChange={(e) => setDiffToVer(e.target.value)} className="px-2 py-1 rounded bg-slate-950 border border-slate-700">
                  {versionList.map((v) => <option key={v.version} value={v.version}>To: {v.version}</option>)}
                  {versionList.length === 0 && <option value="v1.0">To: v1.0</option>}
                </select>
                <button
                  onClick={async () => {
                    try {
                      setDiffResult(await fetchVersionDiff(dealId, diffFromVer, diffToVer));
                    } catch (e: any) {
                      showToast("err", e.message);
                    }
                  }}
                  className="px-3 py-1 rounded bg-sky-600 hover:bg-sky-500 text-white font-semibold"
                >
                  Compare Versions
                </button>
              </div>
            </div>

            {versionList.length > 0 && (
              <div className="overflow-auto">
                <table className="w-full text-xs font-mono">
                  <thead className="bg-slate-900/80 text-slate-400 text-[11px]">
                    <tr>
                      <th className="text-left px-3 py-1.5">Version</th>
                      <th className="text-left px-3 py-1.5">Parent</th>
                      <th className="text-left px-3 py-1.5">Actor</th>
                      <th className="text-left px-3 py-1.5">Parity</th>
                      <th className="text-left px-3 py-1.5">Policy</th>
                      <th className="text-left px-3 py-1.5">Reason</th>
                      <th className="text-left px-3 py-1.5">Historical Downloads</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {versionList.map((v) => (
                      <tr key={v.version_pk}>
                        <td className="px-3 py-2 text-amber-300 font-bold">{v.version}</td>
                        <td className="px-3 py-2 text-slate-400">{v.parent_version || "BASE"}</td>
                        <td className="px-3 py-2 text-slate-300">{v.created_by}</td>
                        <td className="px-3 py-2 text-emerald-400">{v.parity_summary}</td>
                        <td className="px-3 py-2 text-slate-200">{v.overall_policy}</td>
                        <td className="px-3 py-2 font-sans text-slate-400 max-w-xs truncate">{v.reason}</td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2 text-[11px]">
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/excel?version=${v.version}`} className="text-emerald-400 hover:underline">Excel</a>
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note?version=${v.version}`} className="text-indigo-300 hover:underline">DOCX</a>
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note_pdf?version=${v.version}`} className="text-sky-300 hover:underline">PDF</a>
                            <a href={`${API_BASE}/api/v1/deals/${dealId}/download/exceptions?version=${v.version}`} className="text-amber-300 hover:underline">Exc</a>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {diffResult && (
              <div className="p-3 rounded bg-slate-950 border border-sky-500/40 space-y-2 text-xs font-mono">
                <div className="text-sky-300 font-bold">
                  Diff ({diffResult.from_version} → {diffResult.to_version}): {diffResult.metrics_changed.length} metric delta(s) | {diffResult.compliance_changed.length} compliance delta(s) | {diffResult.exceptions_changed.length} exception delta(s)
                </div>
                {diffResult.metrics_changed.map((mc) => (
                  <div key={mc.metric_code} className="text-[11px]">
                    <span className="text-amber-300">{mc.metric_code}</span> ({mc.metric_name}):{" "}
                    <span className="text-rose-300 line-through">{mc.before ?? "NONE"}</span> →{" "}
                    <span className="text-emerald-300 font-bold">{mc.after ?? "NONE"}</span>
                  </div>
                ))}
                {diffResult.compliance_changed.map((cc) => (
                  <div key={cc.rule_id} className="text-[11px]">
                    <span className="text-sky-300">{cc.rule_id}</span> ({cc.rule_name}):{" "}
                    <span className="text-rose-300">{cc.status_before}</span> →{" "}
                    <span className="text-emerald-300 font-bold">{cc.status_after}</span>
                  </div>
                ))}
                {diffResult.exceptions_changed.map((ec) => (
                  <div key={ec.base_id} className="text-[11px]">
                    <span className="text-indigo-300">{ec.base_id}</span> [{ec.change}]:{" "}
                    <span className="text-slate-400">{ec.before ?? "NONE"}</span> →{" "}
                    <span className="text-emerald-300">{ec.after ?? "CLEARED"}</span>
                  </div>
                ))}
                {diffResult.metrics_changed.length === 0 && diffResult.compliance_changed.length === 0 && diffResult.exceptions_changed.length === 0 && (
                  <div className="text-slate-400 text-[11px]">No deltas between {diffResult.from_version} and {diffResult.to_version}.</div>
                )}
              </div>
            )}
          </div>

          {/* Exceptions */}
          <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-3">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-200">
              <ShieldAlert className="w-4 h-4 text-rose-400" /> Exceptions &amp; Cross-Document Conflict Arbitrator ({summary.exceptions.length})
            </div>
            <div className="space-y-2.5">
              {summary.exceptions.map((ex) => (
                <div key={ex.exception_id} className="p-3 rounded bg-slate-950 border border-slate-800 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                    <div className="flex items-center gap-2">
                      <span className="text-amber-300 font-bold">{ex.exception_id}</span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">{ex.origin}</span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">{ex.category}</span>
                      <span className={`px-1.5 py-0.5 rounded font-bold ${ex.severity === "BLOCKER" ? "bg-rose-950 text-rose-300" : ex.severity === "HIGH" ? "bg-amber-950 text-amber-300" : "bg-slate-800 text-slate-300"}`}>
                        {ex.severity}
                      </span>
                    </div>
                    <span className={`font-bold ${ex.adjudication_status === "OPEN" ? "text-rose-400" : "text-emerald-400"}`}>
                      {ex.adjudication_status}
                    </span>
                  </div>
                  <div className="text-xs text-slate-200">{ex.detected_condition}</div>

                  {ex.adjudication_status === "OPEN" && !isReadOnly && (
                    <div className="pt-1 space-y-2">
                      <input
                        value={exReason[ex.exception_id] ?? "Adjudicated per Tier-1 source hierarchy"}
                        onChange={(e) => setExReason({ ...exReason, [ex.exception_id]: e.target.value })}
                        className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-xs"
                        placeholder="Mandatory adjudication rationale..."
                      />
                      <div className="flex flex-wrap gap-2">
                        {(ex.competing_values && ex.competing_values.length > 0
                          ? ex.competing_values
                          : [{ rank: 1, source: "Reviewer Acknowledgement", value: "ACKNOWLEDGED" }]
                        ).map((cv: any, i: number) => (
                          <button
                            key={i}
                            onClick={async () => {
                              try {
                                await postJson(
                                  `/api/v1/exceptions/${ex.exception_id}/resolve`,
                                  { selected_value: String(cv.value), selected_source: String(cv.source), rationale: exReason[ex.exception_id] || "Adjudicated" },
                                  actorId,
                                  role
                                );
                                showToast("ok", `Resolved ${ex.exception_id} -> ${cv.value}`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="px-2.5 py-1 rounded bg-emerald-700/80 hover:bg-emerald-600 text-white text-xs font-mono"
                          >
                            Select [R{cv.rank}]: {cv.value} ({cv.source})
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* Tamper-Evident Audit Log */}
          <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-2">
            <div className="flex items-center justify-between text-xs font-mono">
              <span className="font-bold text-slate-200 flex items-center gap-1.5">
                <FileCheck className="w-4 h-4 text-emerald-400" /> Append-Only SHA-256 Audit Chain (Latest 15)
              </span>
              <span className="text-emerald-400">Head: {summary.audit_chain.head_hash?.slice(0, 20)}…</span>
            </div>
            <div className="max-h-56 overflow-auto divide-y divide-slate-800/60 text-[11px] font-mono">
              {summary.audit_events.slice(0, 15).map((ev) => (
                <div key={ev.event_id} className="py-1.5 flex items-center justify-between gap-3">
                  <div className="truncate">
                    <span className="text-slate-500">#{ev.seq_no}</span>{" "}
                    <span className="text-amber-300">{ev.action}</span>{" "}
                    <span className="text-slate-300">[{ev.actor_id} | {ev.version}]</span>{" "}
                    <span className="text-slate-400">{ev.target_ref} → {ev.after_value}</span>
                  </div>
                  <span className="text-slate-500 shrink-0">{ev.event_hash.slice(0, 10)}…</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* SCREEN 5 (P-19): IN-APP 10-SECTION IC NOTE PREVIEW & SIGN-OFF       */}
      {/* =================================================================== */}
      {screen === 5 && (
        <div className="p-5 max-w-5xl mx-auto w-full space-y-4">
          <div className="bg-[#111827] border border-slate-800 rounded-lg p-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <BookOpen className="w-4 h-4 text-amber-400" />
                IC Appraisal Note Preview — {summary.deal.issuer_name} ({summary.deal.current_version})
              </div>
              <div className="text-xs font-mono text-slate-400 mt-1">
                Profile: {dealProfile} | Policy Gate: {summary.deal.overall_policy_status} | Section Sign-Offs: {approvedSections} / 9 Approved
              </div>
            </div>
            <div className="flex items-center gap-2">
              <a
                href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note`}
                className="px-3 py-1.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold flex items-center gap-1"
              >
                <Download className="w-3.5 h-3.5" /> Download Word (.docx)
              </a>
              <a
                href={`${API_BASE}/api/v1/deals/${dealId}/download/ic_note_pdf`}
                className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold flex items-center gap-1"
              >
                <Download className="w-3.5 h-3.5" /> Download PDF (.pdf)
              </a>
            </div>
          </div>

          {Boolean(summary.deal.stale_watermark) && (
            <div className="p-3 rounded bg-rose-950/60 border border-rose-500 text-rose-200 text-xs font-mono font-bold">
              [!] {summary.deal.stale_watermark_note || "STALE MARKET DATA WATERMARK ACTIVE (>24h TTL)"}
            </div>
          )}

          <div className="space-y-3">
            {icSections.map((sec) => {
              const isBlankSec10 = sec.section_number === 10;
              return (
                <div key={sec.section_id} className="bg-[#111827] border border-slate-800 rounded-lg p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                    <div className="text-sm font-bold text-white">
                      {sec.section_number}. {sec.section_name}
                    </div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                          sec.reviewer_status === "APPROVED"
                            ? "bg-emerald-950 text-emerald-300 border border-emerald-500/40"
                            : sec.reviewer_status === "NEEDS_REVISION"
                            ? "bg-rose-950 text-rose-300 border border-rose-500/40"
                            : "bg-slate-800 text-amber-300 border border-slate-700"
                        }`}
                      >
                        {sec.reviewer_status}
                      </span>
                      {!isBlankSec10 && !isReadOnly && (
                        <>
                          <button
                            onClick={async () => {
                              try {
                                await postJson(
                                  `/api/v1/deals/${dealId}/ic-sections/${sec.section_id}/review`,
                                  { reviewer_status: "APPROVED", note: `Approved Section ${sec.section_number}` },
                                  actorId,
                                  role
                                );
                                showToast("ok", `Section ${sec.section_number} marked APPROVED`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="px-2 py-1 rounded bg-emerald-700/80 hover:bg-emerald-600 text-white text-[11px] font-mono flex items-center gap-1"
                          >
                            <CheckCircle2 className="w-3 h-3" /> Approve
                          </button>
                          <button
                            onClick={async () => {
                              try {
                                await postJson(
                                  `/api/v1/deals/${dealId}/ic-sections/${sec.section_id}/review`,
                                  { reviewer_status: "NEEDS_REVISION", note: `Flagged Section ${sec.section_number} for revision` },
                                  actorId,
                                  role
                                );
                                showToast("ok", `Section ${sec.section_number} flagged NEEDS_REVISION`);
                                await reload();
                              } catch (e: any) {
                                showToast("err", e.message);
                              }
                            }}
                            className="px-2 py-1 rounded bg-amber-600/80 hover:bg-amber-500 text-slate-950 text-[11px] font-mono font-bold"
                          >
                            Flag Revision
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {isBlankSec10 ? (
                    <div className="p-3 rounded bg-amber-950/30 border border-amber-500/40 text-xs text-amber-200 font-mono space-y-1">
                      <div className="font-bold flex items-center gap-1.5">
                        <AlertTriangle className="w-4 h-4 text-amber-400" />
                        ZERO AUTO-DECISIONS GOVERNANCE GUARD
                      </div>
                      <div>
                        Final Committee View (Bid / Do Not Bid / Defer), Approved Bid Size, Route, Covenants, and 4-Eyes Sign-Off
                        are intentionally left BLANK in Word &amp; PDF deliverables for completion strictly by AU Bankers.
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-2 text-xs">
                      {sec.verified_facts.map((vf, idx) => (
                        <div key={`ext-${idx}`} className="flex items-start gap-2">
                          <span className="px-1.5 py-0.5 rounded bg-sky-950 border border-sky-500/40 text-sky-300 font-mono text-[10px] shrink-0">
                            EXT
                          </span>
                          <span className="text-slate-200">{vf.replace(/^\[EXT[^\]]*\]\s*/, "")}</span>
                        </div>
                      ))}
                      {sec.calculated_facts.map((cf, idx) => (
                        <div key={`calc-${idx}`} className="flex items-start gap-2">
                          <span className="px-1.5 py-0.5 rounded bg-emerald-950 border border-emerald-500/40 text-emerald-300 font-mono text-[10px] shrink-0">
                            CALC
                          </span>
                          <span className="text-slate-100">{cf.replace(/^\[CALC[^\]]*\]\s*/, "")}</span>
                        </div>
                      ))}
                      {sec.narrative_ai_synth && (
                        <div className="p-2.5 rounded bg-indigo-950/40 border border-indigo-500/40 flex items-start gap-2">
                          <span className="px-1.5 py-0.5 rounded bg-indigo-900 text-indigo-200 font-mono text-[10px] shrink-0">
                            AI-SYNTH
                          </span>
                          <span className="text-indigo-100 italic">{sec.narrative_ai_synth}</span>
                        </div>
                      )}
                      {sec.dropped_claims.length > 0 && (
                        <div className="p-2 rounded bg-rose-950/40 border border-rose-500/40 text-[11px] font-mono text-rose-300">
                          Claim Verifier stripped {sec.dropped_claims.length} unbound numeric claim(s): {sec.dropped_claims.join(" | ")}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
            {icSections.length === 0 && (
              <div className="p-8 text-center text-xs text-slate-500 bg-[#111827] border border-slate-800 rounded-lg">
                No IC Note sections compiled yet. Run the Full Appraisal Pipeline on Screen 1 first.
              </div>
            )}
          </div>
        </div>
      )}

      {/* + NEW IPO DEAL MODAL */}
      {showNewDeal && !isReadOnly && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <div className="bg-[#111827] border border-slate-700 rounded-xl p-5 w-full max-w-md space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <FileText className="w-4 h-4 text-amber-400" /> Create New IPO Appraisal Deal
              </div>
              <button onClick={() => setShowNewDeal(false)} className="text-slate-400 hover:text-white"><X className="w-4 h-4" /></button>
            </div>
            <div className="space-y-2.5 text-xs">
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">Deal ID (unique slug)</label>
                <input value={newDealId} onChange={(e) => setNewDealId(e.target.value)} placeholder="e.g. ACME-DEFENCE-2026" className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono" />
              </div>
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">Issuer Legal Name</label>
                <input value={newIssuer} onChange={(e) => setNewIssuer(e.target.value)} placeholder="e.g. Acme Defence Systems Ltd." className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700" />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-[10px] text-slate-400 mb-1">As-Of Date</label>
                  <input type="date" value={newAsOf} onChange={(e) => setNewAsOf(e.target.value)} className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono" />
                </div>
                <div>
                  <label className="block text-[10px] text-slate-400 mb-1">IPO Profile</label>
                  <select value={newProfile} onChange={(e) => setNewProfile(e.target.value as "MAINBOARD" | "SME")} className="w-full px-3 py-1.5 rounded bg-slate-950 border border-slate-700 font-mono">
                    <option value="MAINBOARD">MAINBOARD</option>
                    <option value="SME">SME (SEBI Reg 261)</option>
                  </select>
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setShowNewDeal(false)} className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-xs">Cancel</button>
              <button
                disabled={!newDealId.trim() || !newIssuer.trim()}
                onClick={async () => {
                  try {
                    const res = await postJson(
                      "/api/v1/deals",
                      { deal_id: newDealId.trim(), issuer_name: newIssuer.trim(), as_of_date: newAsOf, profile: newProfile },
                      actorId,
                      role
                    );
                    setShowNewDeal(false);
                    setNewDealId("");
                    setNewIssuer("");
                    await reloadDealsList();
                    setDealId(res.deal.deal_id);
                    setScreen(1);
                    showToast("ok", `Created deal ${res.deal.deal_id} (${newProfile}). Upload RHP PDF on Screen 1.`);
                  } catch (e: any) {
                    showToast("err", e.message);
                  }
                }}
                className="px-4 py-1.5 rounded bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-bold text-xs"
              >
                Create Deal
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
