import React, { useEffect, useState, useCallback } from "react";
import {
    ShieldAlert,
    CheckCircle2,
    FileSearch,
    Upload,
    RefreshCw,
    Download,
    Lock,
    MessageSquarePlus,
    ScanLine,
    Scale,
    ArrowUpRight,
    AlertTriangle,
} from "lucide-react";
import { API_BASE, fetchSummary, postJson, uploadDocument, type DealSummary, type LineageField, type MetricItem } from "./api";
import { PdfSourceViewer } from "./components/PdfSourceViewer";

type ScreenTab = 1 | 2 | 3 | 4;

export default function App() {
    const [data, setData] = useState<DealSummary | null>(null);
    const [screen, setScreen] = useState<ScreenTab>(2);
    const [role, setRole] = useState<"MAKER" | "CHECKER">("MAKER");
    const [sheetTab, setSheetTab] = useState<"02_Financials" | "08_Guard_Tests">("02_Financials");
    const [search, setSearch] = useState("");
    const [selectedMetric, setSelectedMetric] = useState<MetricItem | null>(null);
    const [activeField, setActiveField] = useState<LineageField | null>(null);
    const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);

    // Interactive form states
    const [commentText, setCommentText] = useState("");
    const [uploadFile, setUploadFile] = useState<File | null>(null);
    const [uploadType, setUploadType] = useState("PUBLIC_SNAPSHOT");
    const [uploadConf, setUploadConf] = useState("PUBLIC");
    const [uploadTs, setUploadTs] = useState("2026-10-13T10:00:00Z");
    const [ocrReasons, setOcrReasons] = useState<Record<string, string>>({});
    const [ocrValues, setOcrValues] = useState<Record<string, string>>({});
    const [exChoice, setExChoice] = useState<Record<string, { val: string; src: string; rationale: string }>>({});
    const [approvalNote, setApprovalNote] = useState("Verified 19/19 LibreOffice parity, citations, and exception rationales.");

    const actorId = role === "MAKER" ? "maker_dcm_01" : "checker_dcm_02";

    const showToast = (kind: "ok" | "err", msg: string) => {
        setToast({ kind, msg });
        setTimeout(() => setToast(null), 4000);
    };

    const reload = useCallback(async () => {
        try {
            const s = await fetchSummary("TONBO-2026");
            setData(s);
            setSelectedMetric((prev) => {
                const next = prev ? s.metrics.find((m) => m.metric_code === prev.metric_code) : s.metrics.find((m) => m.metric_code === "M-06") || s.metrics[0];
                if (next && !activeField) setActiveField(next.lineage_fields[0] ?? null);
                return next ?? null;
            });
        } catch (e: any) {
            showToast("err", `Backend unreachable: ${e.message}`);
        }
    }, [activeField]);

    useEffect(() => {
        void reload();
    }, [reload]);

    const visibleMetrics = (data?.metrics || []).filter(
        (m) =>
            m.sheet_target === sheetTab &&
            (m.metric_code.toLowerCase().includes(search.toLowerCase()) ||
                m.metric_name.toLowerCase().includes(search.toLowerCase()))
    );

    // Keyboard J/K navigation on Screen 2
    useEffect(() => {
        if (screen !== 2) return;
        const onKey = (e: KeyboardEvent) => {
            if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement as HTMLElement)?.tagName)) return;
            const idx = visibleMetrics.findIndex((m) => m.metric_code === selectedMetric?.metric_code);
            if (e.key.toLowerCase() === "j" && idx < visibleMetrics.length - 1) {
                const n = visibleMetrics[idx + 1];
                setSelectedMetric(n);
                setActiveField(n.lineage_fields[0] ?? null);
            } else if (e.key.toLowerCase() === "k" && idx > 0) {
                const p = visibleMetrics[idx - 1];
                setSelectedMetric(p);
                setActiveField(p.lineage_fields[0] ?? null);
            }
        };
        window.addEventListener("keydown", onKey);
        return () => window.removeEventListener("keydown", onKey);
    }, [screen, visibleMetrics, selectedMetric]);

    const handleRegenerate = async () => {
        try {
            const r = await postJson("/api/v1/deals/TONBO-2026/regenerate", { reason: "Additive regeneration from Reviewer Workbench" }, actorId, role);
            showToast("ok", `Generated additive ${r.new_version} (preserved ${r.previous_version} untouched)`);
            await reload();
        } catch (e: any) {
            showToast("err", e.message);
        }
    };

    const handleApprove = async () => {
        try {
            const r = await postJson("/api/v1/deals/TONBO-2026/approve", { approval_note: approvalNote }, actorId, role);
            showToast("ok", `4-Eyes Approved by ${r.checker_id} (${r.version})`);
            await reload();
        } catch (e: any) {
            showToast("err", e.message);
        }
    };

    const handleComment = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!selectedMetric || !commentText.trim()) return;
        try {
            await postJson("/api/v1/deals/TONBO-2026/comments", { target_type: "METRIC", target_id: selectedMetric.metric_code, body: commentText.trim() }, actorId, role);
            setCommentText("");
            showToast("ok", `Comment logged to audit chain on ${selectedMetric.metric_code}`);
            await reload();
        } catch (e: any) {
            showToast("err", e.message);
        }
    };

    const handleUpload = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!uploadFile) return;
        try {
            const r = await uploadDocument("TONBO-2026", uploadFile, uploadType, uploadConf, uploadTs, actorId);
            setUploadFile(null);
            showToast("ok", `Ingested ${r.doc_id} (${r.detected_type}) | SHA-256 ${r.sha256.slice(0, 12)}...`);
            await reload();
        } catch (e: any) {
            showToast("err", e.message);
        }
    };

    if (!data) {
        return (
            <div className="h-screen flex items-center justify-center bg-[#0B0F17] text-slate-300 font-mono text-sm">
                Connecting to AU Nirnay FastAPI engine ({API_BASE})...
            </div>
        );
    }

    const pendingOcr = data.ocr_items.filter((i) => i.validation_status === "NEEDS_REVIEW").length;

    return (
        <div className="min-h-screen flex flex-col bg-[#0B0F17] text-slate-100">
            {/* TOP INSTITUTIONAL GOVERNANCE BAR */}
            <header className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 bg-[#0F1623] border-b border-slate-800">
                <div className="flex items-center gap-3">
                    <div className="w-8 h-8 rounded bg-amber-500/20 border border-amber-500/50 flex items-center justify-center font-mono font-bold text-amber-400">
                        AU
                    </div>
                    <div>
                        <div className="font-bold tracking-wide text-sm text-white">AU NIRNAY</div>
                        <div className="text-[10px] font-mono text-slate-400">IPO APPRAISAL &amp; AUDIT ENGINE</div>
                    </div>
                    <div className="h-6 w-px bg-slate-800 mx-1" />
                    <div className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-xs font-mono">
                        <span className="text-slate-100 font-semibold">{data.deal.issuer_name}</span>
                        <span className="text-slate-500 mx-2">|</span>
                        <span className="text-slate-400">As-Of {data.deal.as_of_date}</span>
                    </div>
                    <span className="px-2 py-1 rounded bg-slate-800 border border-slate-700 text-xs font-mono text-amber-300">
                        {data.deal.current_version}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/40 text-indigo-300 text-[11px] font-mono">
                        {(data.deal as any).profile || "MAINBOARD"}
                    </span>
                    <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-xs font-mono">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        {data.parity_summary.passed}/{data.parity_summary.total} PARITY OK
                    </span>
                    <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-rose-500/15 border border-rose-500/40 text-rose-300 text-xs font-mono">
                        <ShieldAlert className="w-3.5 h-3.5" />
                        POLICY: {data.deal.overall_policy_status}
                    </span>
                </div>

                <div className="flex items-center gap-2">
                    <div className="flex items-center bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs font-mono">
                        <span className="text-slate-400 mr-1.5">ROLE:</span>
                        <select
                            value={role}
                            onChange={(e) => setRole(e.target.value as "MAKER" | "CHECKER")}
                            className="bg-transparent text-amber-300 focus:outline-none cursor-pointer"
                        >
                            <option value="MAKER" className="bg-slate-900">MAKER (maker_dcm_01)</option>
                            <option value="CHECKER" className="bg-slate-900">CHECKER (checker_dcm_02)</option>
                        </select>
                    </div>
                    <button
                        onClick={handleRegenerate}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-amber-500/50 text-amber-300 text-xs font-mono"
                    >
                        <RefreshCw className="w-3.5 h-3.5" /> Regenerate
                    </button>
                    <a
                        href={`${API_BASE}/api/v1/deals/TONBO-2026/download/excel`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold text-xs"
                    >
                        <Download className="w-3.5 h-3.5" /> Excel (.xlsx)
                    </a>
                    <a
                        href={`${API_BASE}/api/v1/deals/TONBO-2026/download/ic_note`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-100 text-xs"
                    >
                        <Download className="w-3.5 h-3.5" /> IC Note (.docx)
                    </a>
                    <a
                        href={`${API_BASE}/api/v1/deals/TONBO-2026/download/ic_note_pdf`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-sky-300 text-xs"
                    >
                        <Download className="w-3.5 h-3.5" /> IC Note (.pdf)
                    </a>
                    <a
                        href={`${API_BASE}/api/v1/deals/TONBO-2026/download/exceptions`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-100 text-xs"
                    >
                        <Download className="w-3.5 h-3.5" /> Exceptions (.xlsx)
                    </a>
                </div>
            </header>

            {/* 4-SCREEN NAVIGATION BAR */}
            <nav className="flex items-center justify-between px-4 bg-[#111827] border-b border-slate-800">
                <div className="flex gap-1">
                    {[
                        { id: 1 as ScreenTab, label: "1. Ingest Registry", icon: Upload },
                        { id: 2 as ScreenTab, label: "2. Click-to-Source", icon: FileSearch },
                        { id: 3 as ScreenTab, label: `3. OCR Crops (${pendingOcr})`, icon: ScanLine },
                        { id: 4 as ScreenTab, label: "4. Adjudicate & Audit", icon: Scale },
                    ].map((t) => {
                        const Icon = t.icon;
                        const active = screen === t.id;
                        return (
                            <button
                                key={t.id}
                                onClick={() => setScreen(t.id)}
                                className={`flex items-center gap-2 px-4 py-2.5 text-xs font-mono border-b-2 transition ${active
                                        ? "border-amber-400 text-amber-300 bg-amber-500/10"
                                        : "border-transparent text-slate-400 hover:text-slate-200"
                                    }`}
                            >
                                <Icon className="w-3.5 h-3.5" />
                                {t.label}
                            </button>
                        );
                    })}
                </div>
                <div className="flex items-center gap-3 text-[11px] font-mono">
                    <span className="text-emerald-400">● {data.app_mode} MODE (Qwen2.5-7B + SQLite)</span>
                    <span className="text-slate-500">|</span>
                    <span className={data.deal.approval_status === "CHECKER_APPROVED" ? "text-emerald-300" : "text-amber-300"}>
                        STATUS: {data.deal.approval_status}
                    </span>
                </div>
            </nav>

            {toast && (
                <div
                    className={`px-4 py-2 text-xs font-mono border-b ${toast.kind === "ok"
                            ? "bg-emerald-950/70 border-emerald-500/40 text-emerald-200"
                            : "bg-rose-950/80 border-rose-500/50 text-rose-200"
                        }`}
                >
                    {toast.msg}
                </div>
            )}

            {/* ==================== SCREEN 1: INGEST REGISTRY ==================== */}
            {screen === 1 && (
                <div className="p-6 max-w-6xl mx-auto w-full space-y-6">
                    <form onSubmit={handleUpload} className="p-4 rounded-lg bg-[#111827] border border-slate-800 grid grid-cols-12 gap-3 items-end">
                        <div className="col-span-4">
                            <label className="block text-[11px] font-mono text-slate-400 mb-1">Upload Filing / Policy / Snapshot</label>
                            <input
                                type="file"
                                onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                                className="w-full text-xs text-slate-300 file:mr-2 file:px-3 file:py-1.5 file:rounded file:border-0 file:bg-slate-800 file:text-amber-300"
                            />
                        </div>
                        <div className="col-span-2">
                            <label className="block text-[11px] font-mono text-slate-400 mb-1">Document Class</label>
                            <select value={uploadType} onChange={(e) => setUploadType(e.target.value)} className="w-full px-2 py-1.5 text-xs bg-slate-950 border border-slate-700 rounded">
                                <option value="RHP">RHP / DRHP</option>
                                <option value="ANCHOR_LETTER">Anchor Letter</option>
                                <option value="INVESTMENT_POLICY">Investment Policy (Scan)</option>
                                <option value="CME_SUMMARY">CME Summary</option>
                                <option value="PUBLIC_SNAPSHOT">Market Snapshot</option>
                            </select>
                        </div>
                        <div className="col-span-2">
                            <label className="block text-[11px] font-mono text-slate-400 mb-1">Confidentiality</label>
                            <select value={uploadConf} onChange={(e) => setUploadConf(e.target.value)} className="w-full px-2 py-1.5 text-xs bg-slate-950 border border-slate-700 rounded">
                                <option value="PUBLIC">PUBLIC</option>
                                <option value="INTERNAL">INTERNAL</option>
                                <option value="RESTRICTED">RESTRICTED</option>
                            </select>
                        </div>
                        <div className="col-span-2">
                            <label className="block text-[11px] font-mono text-slate-400 mb-1">Retrieval Timestamp</label>
                            <input value={uploadTs} onChange={(e) => setUploadTs(e.target.value)} className="w-full px-2 py-1.5 text-xs font-mono bg-slate-950 border border-slate-700 rounded" />
                        </div>
                        <div className="col-span-2">
                            <button type="submit" disabled={!uploadFile} className="w-full px-3 py-1.5 rounded bg-amber-500 disabled:opacity-40 text-slate-950 font-semibold text-xs">
                                Ingest &amp; Hash
                            </button>
                        </div>
                    </form>

                    <div className="rounded-lg bg-[#111827] border border-slate-800 overflow-hidden">
                        <div className="px-4 py-3 border-b border-slate-800 flex justify-between items-center">
                            <h2 className="text-sm font-mono font-semibold text-slate-200">Registered Source Documents ({data.documents.length})</h2>
                            <span className="text-xs font-mono text-slate-400">24h Freshness TTL enforced on PUBLIC_SNAPSHOT</span>
                        </div>
                        <table className="w-full text-left text-xs font-mono">
                            <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
                                <tr>
                                    <th className="px-4 py-2.5">Doc ID</th>
                                    <th className="px-4 py-2.5">File Name</th>
                                    <th className="px-4 py-2.5">Detected Type</th>
                                    <th className="px-4 py-2.5">Class</th>
                                    <th className="px-4 py-2.5">Pages</th>
                                    <th className="px-4 py-2.5">SHA-256 Checksum</th>
                                    <th className="px-4 py-2.5">TTL Status</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800">
                                {data.documents.map((d) => (
                                    <tr key={d.doc_id} className="hover:bg-slate-800/40">
                                        <td className="px-4 py-2.5 text-amber-300">{d.doc_id}</td>
                                        <td className="px-4 py-2.5 text-slate-100">{d.file_name}</td>
                                        <td className="px-4 py-2.5">{d.detected_type}</td>
                                        <td className="px-4 py-2.5">
                                            <span className={`px-2 py-0.5 rounded text-[10px] ${d.confidentiality === "RESTRICTED" ? "bg-rose-500/20 text-rose-300" : "bg-slate-800 text-slate-300"}`}>
                                                {d.confidentiality}
                                            </span>
                                        </td>
                                        <td className="px-4 py-2.5">{d.page_count}</td>
                                        <td className="px-4 py-2.5 text-slate-400">{String(d.sha256_checksum).slice(0, 22)}...</td>
                                        <td className="px-4 py-2.5">
                                            {d.stale_24h ? (
                                                <span className="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40">STALE (&gt;24h TTL)</span>
                                            ) : (
                                                <span className="text-emerald-400">VERIFIED</span>
                                            )}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}

            {/* ==================== SCREEN 2: CLICK-TO-SOURCE ==================== */}
            {screen === 2 && (
                <div className="flex-1 grid grid-cols-12 h-[calc(100vh-140px)] overflow-hidden">
                    <div className="col-span-6 flex flex-col border-r border-slate-800 overflow-hidden">
                        <div className="flex items-center justify-between px-4 py-2.5 bg-[#111827] border-b border-slate-800">
                            <div className="flex gap-2">
                                {(["02_Financials", "08_Guard_Tests"] as const).map((tab) => (
                                    <button
                                        key={tab}
                                        onClick={() => {
                                            setSheetTab(tab);
                                            const first = data.metrics.find((m) => m.sheet_target === tab);
                                            if (first) {
                                                setSelectedMetric(first);
                                                setActiveField(first.lineage_fields[0] ?? null);
                                            }
                                        }}
                                        className={`px-3 py-1 rounded text-xs font-mono border ${sheetTab === tab
                                                ? "bg-amber-500/15 border-amber-500/60 text-amber-300"
                                                : "bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200"
                                            }`}
                                    >
                                        {tab}
                                    </button>
                                ))}
                            </div>
                            <input
                                value={search}
                                onChange={(e) => setSearch(e.target.value)}
                                placeholder="Filter metric... [J/K]"
                                className="px-2.5 py-1 text-xs font-mono bg-slate-950 border border-slate-700 rounded w-44 focus:outline-none focus:border-amber-400"
                            />
                        </div>

                        <div className="flex-1 overflow-y-auto">
                            <table className="w-full text-left border-collapse">
                                <thead className="sticky top-0 bg-[#0F172A] text-[11px] font-mono text-slate-400 border-b border-slate-800">
                                    <tr>
                                        <th className="px-3 py-2">CODE</th>
                                        <th className="px-3 py-2">METRIC / WORKING LINE</th>
                                        <th className="px-3 py-2 text-right">VALUE</th>
                                        <th className="px-3 py-2 text-center">STATUS / GUARD</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-800/70 text-xs">
                                    {visibleMetrics.map((m) => {
                                        const active = m.metric_code === selectedMetric?.metric_code;
                                        const guarded = m.exception_status !== "OK";
                                        return (
                                            <tr
                                                key={m.metric_id}
                                                onClick={() => {
                                                    setSelectedMetric(m);
                                                    setActiveField(m.lineage_fields[0] ?? null);
                                                }}
                                                className={`cursor-pointer transition ${active ? "bg-amber-500/15 border-l-2 border-l-amber-400" : "hover:bg-slate-800/40"
                                                    }`}
                                            >
                                                <td className="px-3 py-2.5 font-mono text-slate-400">{m.metric_code}</td>
                                                <td className="px-3 py-2.5 text-slate-100 font-medium">{m.metric_name}</td>
                                                <td className={`px-3 py-2.5 text-right font-mono font-semibold ${guarded ? "text-rose-300" : "text-emerald-300"}`}>
                                                    {m.display_value}
                                                </td>
                                                <td className="px-3 py-2.5 text-center">
                                                    {guarded ? (
                                                        <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-rose-500/15 border border-rose-500/40 text-rose-300">
                                                            GUARD [{m.exception_status}]
                                                        </span>
                                                    ) : (
                                                        <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 border border-emerald-500/40 text-emerald-300">
                                                            VERIFIED (Δ=0)
                                                        </span>
                                                    )}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>

                        {/* FORMULA LINEAGE + INLINE COMMENT DRAWER */}
                        {selectedMetric && (
                            <div className="p-3.5 bg-[#111827] border-t border-slate-800 space-y-2.5">
                                <div className="flex items-center justify-between text-xs font-mono">
                                    <span className="text-amber-300 font-semibold">
                                        LINEAGE TRACE — {selectedMetric.metric_code} ({selectedMetric.sheet_target}!{selectedMetric.excel_cell})
                                    </span>
                                    <span className="text-slate-400">{selectedMetric.lineage_note}</span>
                                </div>
                                <div className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-xs font-mono text-amber-200 overflow-x-auto">
                                    fx {selectedMetric.formula_excel}
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                    {selectedMetric.lineage_fields.map((lf) => (
                                        <button
                                            key={lf.field_id}
                                            onClick={() => setActiveField(lf)}
                                            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-mono border ${activeField?.field_id === lf.field_id
                                                    ? "bg-amber-500/20 border-amber-400 text-amber-200"
                                                    : "bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500"
                                                }`}
                                        >
                                            {lf.field_name} ({lf.period}): {lf.raw_value} → p.{lf.printed_page ?? lf.pdf_page}
                                            <ArrowUpRight className="w-3 h-3" />
                                        </button>
                                    ))}
                                </div>
                                <form onSubmit={handleComment} className="flex gap-2">
                                    <input
                                        value={commentText}
                                        onChange={(e) => setCommentText(e.target.value)}
                                        placeholder={`Log threaded reviewer note on ${selectedMetric.metric_code}...`}
                                        className="flex-1 px-2.5 py-1.5 text-xs bg-slate-950 border border-slate-700 rounded focus:outline-none focus:border-amber-400"
                                    />
                                    <button type="submit" className="inline-flex items-center gap-1 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-xs">
                                        <MessageSquarePlus className="w-3.5 h-3.5" /> Comment
                                    </button>
                                </form>
                            </div>
                        )}
                    </div>

                    <div className="col-span-6 overflow-hidden">
                        <PdfSourceViewer field={activeField} />
                    </div>
                </div>
            )}

            {/* ==================== SCREEN 3: OCR CROPS ==================== */}
            {screen === 3 && (
                <div className="p-6 max-w-6xl mx-auto w-full space-y-4">
                    <div className="flex justify-between items-center">
                        <h2 className="text-sm font-mono font-semibold text-amber-300">
                            Uncertain / Scanned Policy Clause Verification Queue ({data.ocr_items.length} items)
                        </h2>
                        <span className="text-xs font-mono text-slate-400">Formula: Conf = 0.55·S_OCR + 0.45·S_Agree (Mandatory Human Gate)</span>
                    </div>

                    {data.ocr_items.length === 0 ? (
                        <div className="p-6 rounded bg-[#111827] border border-slate-800 text-xs font-mono text-slate-400">
                            No OCR crop items yet. Apply the `det_limit_side_len=1800` update in `backend/api_server.py` and refresh.
                        </div>
                    ) : (
                        data.ocr_items.map((it) => (
                            <div key={it.item_id} className="grid grid-cols-12 gap-4 p-4 rounded-lg bg-[#111827] border border-slate-800">
                                <div className="col-span-7 space-y-2">
                                    <div className="text-xs font-mono text-slate-400">
                                        {it.source_file} (Scanned Page {it.pdf_page}) — <span className="text-amber-300">{it.clause_anchor}</span>
                                    </div>
                                    <div className="p-2 rounded bg-white border border-slate-700 overflow-x-auto">
                                        <img src={`${API_BASE}/api/v1/crops/${it.crop_png_path}`} alt={it.clause_anchor} className="max-h-28 object-contain" />
                                    </div>
                                    <div className="text-[11px] font-mono text-slate-400">Raw RapidOCR Text: "{it.extracted_text}"</div>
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
                                            value={ocrValues[it.item_id] ?? it.extracted_value}
                                            onChange={(e) => setOcrValues({ ...ocrValues, [it.item_id]: e.target.value })}
                                            className="w-full px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-xs text-emerald-300"
                                        />
                                    </div>
                                    <input
                                        value={ocrReasons[it.item_id] ?? "Verified visually against cropped PDF snippet"}
                                        onChange={(e) => setOcrReasons({ ...ocrReasons, [it.item_id]: e.target.value })}
                                        className="px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded text-xs"
                                        placeholder="Mandatory verification rationale..."
                                    />
                                    <div className="flex gap-2">
                                        <button
                                            onClick={async () => {
                                                try {
                                                    const val = ocrValues[it.item_id] ?? it.extracted_value;
                                                    await postJson(`/api/v1/ocr/${it.item_id}/verify`, {
                                                        confirmed_value: val,
                                                        clause_anchor: it.clause_anchor,
                                                        reason: ocrReasons[it.item_id] || "Verified against cropped snippet",
                                                        action: "CONFIRM",
                                                    }, actorId, role);
                                                    showToast("ok", `Confirmed ${it.item_id} (${val}) and logged SHA-256 audit event`);
                                                    await reload();
                                                } catch (e: any) {
                                                    showToast("err", e.message);
                                                }
                                            }}
                                            className="flex-1 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
                                        >
                                            Confirm
                                        </button>
                                        <button
                                            onClick={async () => {
                                                try {
                                                    const val = ocrValues[it.item_id] ?? it.extracted_value;
                                                    await postJson(`/api/v1/ocr/${it.item_id}/verify`, {
                                                        confirmed_value: val,
                                                        clause_anchor: it.clause_anchor,
                                                        reason: ocrReasons[it.item_id] || "Corrected from cropped snippet",
                                                        action: "REJECT",
                                                    }, actorId, role);
                                                    showToast("ok", `Overrode ${it.item_id} -> ${val} (raw source preserved)`);
                                                    await reload();
                                                } catch (e: any) {
                                                    showToast("err", e.message);
                                                }
                                            }}
                                            className="flex-1 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-slate-950 font-semibold"
                                        >
                                            Override Value
                                        </button>
                                    </div>
                                </div>
                            </div>
                        ))
                    )}
                </div>
            )}

            {/* ==================== SCREEN 4: ADJUDICATE, 4-EYES & AUDIT ==================== */}
            {screen === 4 && (
                <div className="p-6 max-w-7xl mx-auto w-full grid grid-cols-12 gap-6">
                    {/* LEFT: EXCEPTIONS & POLICY REGISTER */}
                    <div className="col-span-7 space-y-5">
                        <div className="rounded-lg bg-[#111827] border border-slate-800 p-4 space-y-3">
                            <h2 className="text-sm font-mono font-semibold text-amber-300 flex items-center gap-2">
                                <AlertTriangle className="w-4 h-4" /> Exception Adjudication Register ({data.exceptions.length})
                            </h2>
                            {data.exceptions.map((ex) => {
                                const choice = exChoice[ex.exception_id] || {
                                    val: ex.competing_values?.[0]?.value || "362.65",
                                    src: ex.competing_values?.[0]?.source || "Oct 10 RHP governs",
                                    rationale: "Rank 1 RHP Restated Financials govern over public snapshot.",
                                };
                                return (
                                    <div key={ex.exception_id} className="p-3 rounded bg-slate-950/80 border border-slate-800 text-xs font-mono space-y-2">
                                        <div className="flex justify-between">
                                            <span className="text-amber-300 font-bold">{ex.exception_id} · {ex.category}</span>
                                            <span className={`px-2 py-0.5 rounded text-[10px] ${ex.adjudication_status === "OPEN" ? "bg-rose-500/20 text-rose-300" : "bg-emerald-500/20 text-emerald-300"}`}>
                                                {ex.adjudication_status}
                                            </span>
                                        </div>
                                        <div className="text-slate-300">{ex.detected_condition}</div>
                                        {ex.competing_values?.length > 0 && ex.adjudication_status === "OPEN" && (
                                            <div className="pt-2 border-t border-slate-800 space-y-2">
                                                <div className="flex gap-3">
                                                    {ex.competing_values.map((cv: any, idx: number) => (
                                                        <label key={idx} className="flex items-center gap-1.5 cursor-pointer text-slate-200">
                                                            <input
                                                                type="radio"
                                                                name={`ex-${ex.exception_id}`}
                                                                checked={choice.val === cv.value}
                                                                onChange={() => setExChoice({ ...exChoice, [ex.exception_id]: { ...choice, val: cv.value, src: cv.source } })}
                                                            />
                                                            <span>{cv.value} Cr ({cv.source})</span>
                                                        </label>
                                                    ))}
                                                </div>
                                                <div className="flex gap-2">
                                                    <input
                                                        value={choice.rationale}
                                                        onChange={(e) => setExChoice({ ...exChoice, [ex.exception_id]: { ...choice, rationale: e.target.value } })}
                                                        className="flex-1 px-2 py-1 bg-slate-900 border border-slate-700 rounded"
                                                    />
                                                    <button
                                                        onClick={async () => {
                                                            try {
                                                                await postJson(`/api/v1/exceptions/${ex.exception_id}/resolve`, {
                                                                    selected_value: choice.val,
                                                                    selected_source: choice.src,
                                                                    rationale: choice.rationale,
                                                                }, actorId, role);
                                                                showToast("ok", `Resolved ${ex.exception_id} -> ${choice.val} Cr (raw source preserved)`);
                                                                await reload();
                                                            } catch (e: any) {
                                                                showToast("err", e.message);
                                                            }
                                                        }}
                                                        className="px-3 py-1 rounded bg-amber-500 text-slate-950 font-semibold"
                                                    >
                                                        Resolve
                                                    </button>
                                                </div>
                                            </div>
                                        )}
                                        {ex.selected_value && <div className="text-emerald-400">Selected: {ex.selected_value}</div>}
                                    </div>
                                );
                            })}
                        </div>

                        {/* POLICY & RBI SFB CME TABLE */}
                        <div className="rounded-lg bg-[#111827] border border-slate-800 overflow-hidden">
                            <div className="px-4 py-2.5 border-b border-slate-800 text-xs font-mono font-semibold text-slate-200">
                                Policy-as-Code &amp; RBI SFB CME Limits ({data.compliance.length} Rules)
                            </div>
                            <table className="w-full text-left text-[11px] font-mono">
                                <thead className="bg-slate-950 text-slate-400 border-b border-slate-800">
                                    <tr>
                                        <th className="px-3 py-2">Rule</th>
                                        <th className="px-3 py-2">Clause</th>
                                        <th className="px-3 py-2">Actual</th>
                                        <th className="px-3 py-2">Status</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-800">
                                    {data.compliance.map((c) => (
                                        <tr key={c.test_id}>
                                            <td className="px-3 py-2 text-slate-200">{c.rule_id} {c.rule_name}</td>
                                            <td className="px-3 py-2 text-slate-400">{c.policy_clause}</td>
                                            <td className="px-3 py-2">{c.actual_value}</td>
                                            <td className="px-3 py-2 text-amber-300">{c.status}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    </div>

                    {/* RIGHT: 4-EYES CHECKER GATE + TAMPER-EVIDENT AUDIT CHAIN */}
                    <div className="col-span-5 space-y-5">
                        <div className="rounded-lg bg-[#111827] border border-slate-800 p-4 space-y-3 text-xs font-mono">
                            <div className="flex items-center justify-between">
                                <span className="text-amber-300 font-semibold flex items-center gap-1.5">
                                    <Lock className="w-4 h-4" /> 4-Eyes Checker Gate (actor ≠ maker)
                                </span>
                                <span className="text-slate-400">Active Role: {role}</span>
                            </div>
                            <div className="p-2.5 rounded bg-slate-950 border border-slate-800 space-y-1 text-slate-300">
                                <div>Current Version : <span className="text-amber-300">{data.deal.current_version}</span></div>
                                <div>Maker ID        : <span className="text-slate-100">{data.deal.maker_id || "—"}</span></div>
                                <div>Checker ID      : <span className="text-emerald-300">{data.deal.checker_id || "PENDING"}</span></div>
                            </div>
                            <input
                                value={approvalNote}
                                onChange={(e) => setApprovalNote(e.target.value)}
                                className="w-full px-2.5 py-1.5 bg-slate-950 border border-slate-700 rounded"
                            />
                            <button
                                onClick={handleApprove}
                                className="w-full py-2 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
                            >
                                Checker Approve &amp; Lock Final Pack
                            </button>
                            <div className="flex gap-2 pt-1">
                                <a href={`${API_BASE}/api/v1/deals/TONBO-2026/download/audit_csv`} className="flex-1 text-center py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700">
                                    Export Audit CSV
                                </a>
                                <a href={`${API_BASE}/api/v1/deals/TONBO-2026/download/audit_json`} target="_blank" rel="noreferrer" className="flex-1 text-center py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700">
                                    Export Audit JSON
                                </a>
                            </div>
                        </div>

                        <div className="rounded-lg bg-[#111827] border border-slate-800 p-4 space-y-2.5 text-xs font-mono">
                            <div className="flex items-center justify-between">
                                <span className="text-slate-200 font-semibold">SHA-256 Audit Chain</span>
                                <span className={`px-2 py-0.5 rounded text-[10px] ${data.audit_chain.intact ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"}`}>
                                    {data.audit_chain.intact ? `INTACT (${data.audit_chain.total}/${data.audit_chain.total})` : "TAMPERED"}
                                </span>
                            </div>
                            <div className="max-h-72 overflow-y-auto space-y-1.5">
                                {data.audit_events.map((ev) => (
                                    <div key={ev.event_id} className="p-2 rounded bg-slate-950 border border-slate-800/80 text-[11px]">
                                        <div className="flex justify-between text-amber-300">
                                            <span>#{ev.seq_no} {ev.action} ({ev.version})</span>
                                            <span className="text-slate-500">{ev.actor_id}</span>
                                        </div>
                                        <div className="text-slate-300 truncate">{ev.target_ref} → {ev.after_value}</div>
                                        <div className="text-[10px] text-slate-500">hash: {String(ev.event_hash).slice(0, 28)}...</div>
                                    </div>
                                ))}
                            </div>
                        </div>
                    </div>
                </div>
            )}

            {/* BOTTOM STATUS BAR */}
            <footer className="px-4 py-1.5 bg-[#090D14] border-t border-slate-800 text-[10px] font-mono text-slate-400 flex justify-between">
                <span>SQLite WAL: Active | Local Ollama: Qwen2.5-7B (temp 0.0) | Headless LibreOffice: {data.parity_summary.passed}/{data.parity_summary.total} (Δ = 0.000000)</span>
                <span>Audit Head: {data.audit_chain.head_hash?.slice(0, 20)}...</span>
            </footer>
        </div>
    );
}