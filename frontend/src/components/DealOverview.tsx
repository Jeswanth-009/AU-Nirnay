import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Clock,
  ExternalLink,
  GitCompare,
  Layers,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { DealSummary } from "../api";

interface DealOverviewProps {
  summary: DealSummary;
  isReadOnly?: boolean;
  onJumpToMetric: (metricCode: string) => void;
  onOpenScreen: (screen: 0 | 1 | 2 | 3 | 4 | 5) => void;
  onOpenCopilot: () => void;
  onAdvanceLifecycle?: (stage: string) => Promise<void>;
}

export const DealOverview: React.FC<DealOverviewProps> = ({
  summary,
  isReadOnly = false,
  onJumpToMetric,
  onOpenScreen,
  onOpenCopilot,
  onAdvanceLifecycle,
}) => {
  const [trajMode, setTrajMode] = useState<"CR" | "MARGIN">("CR");
  const [peerMode, setPeerMode] = useState<"PE" | "RONW">("PE");
  const [anchorMode, setAnchorMode] = useState<"MIX" | "LOCKIN">("MIX");

  const mMap = useMemo(() => {
    const out: Record<string, (typeof summary.metrics)[number]> = {};
    for (const m of summary.metrics) out[m.metric_code] = m;
    return out;
  }, [summary.metrics]);

  const sens = summary.sensitivity_inputs;
  const baseCap = sens?.cap_price || 700;
  const baseFloor = sens?.floor_price || Math.round(baseCap * 0.95);
  const sliderMin = Math.max(10, Math.round(baseFloor * 0.85));
  const sliderMax = Math.round(baseCap * 1.25);

  const [simPrice, setSimPrice] = useState<number>(baseCap);
  useEffect(() => {
    setSimPrice(baseCap);
  }, [baseCap, summary.deal.deal_id]);

  const simMetrics = useMemo(() => {
    if (!sens || !sens.post_shares || simPrice <= 0) return null;
    const mcapCr = (sens.post_shares * simPrice) / 1e7;
    const pe = sens.eps_fy26 && sens.eps_fy26 > 0 ? simPrice / sens.eps_fy26 : null;
    const pb = sens.nav_fy26 && sens.nav_fy26 > 0 ? simPrice / sens.nav_fy26 : null;
    const evCr = mcapCr + sens.debt_fy26_cr - sens.cash_fy26_cr;
    const evEbitda = sens.ebitda_fy26_cr && sens.ebitda_fy26_cr > 0 ? evCr / sens.ebitda_fy26_cr : null;
    const bank1PctCr = mcapCr * 0.01;
    const stopLossPrice = simPrice * 0.95;
    const vsCapPct = baseCap > 0 ? ((simPrice - baseCap) / baseCap) * 100 : 0;
    return { mcapCr, pe, pb, evEbitda, bank1PctCr, stopLossPrice, vsCapPct };
  }, [sens, simPrice, baseCap]);

  // Chart 1 data (₹ Crores + Margins % of Revenue)
  const trajData = useMemo(
    () =>
      (summary.financial_trajectory || [])
        .filter((pt) => pt.revenue_cr !== null || pt.pat_cr !== null || pt.ocf_cr !== null)
        .map((pt) => ({
          ...pt,
          pat_margin:
            pt.revenue_cr && pt.revenue_cr > 0 && pt.pat_cr !== null
              ? Number(((pt.pat_cr / pt.revenue_cr) * 100).toFixed(2))
              : 0,
          ocf_margin:
            pt.revenue_cr && pt.revenue_cr > 0 && pt.ocf_cr !== null
              ? Number(((pt.ocf_cr / pt.revenue_cr) * 100).toFixed(2))
              : 0,
        })),
    [summary.financial_trajectory]
  );

  const peerBench = summary.forensic_radar?.peer_benchmark;
  const effectivePolicyStatus =
    summary.au_policy_suite?.overall_status || summary.deal.overall_policy_status;

  // Chart 2 data (P/E vs RoNW)
  const peerChartData = useMemo(() => {
    const items: Array<{ name: string; val: number; isIssuer: boolean }> = [];
    if (peerMode === "PE") {
      const issuerPe = peerBench?.issuer_pe;
      if (issuerPe && issuerPe > 0) {
        items.push({
          name: `${summary.deal.issuer_name.split(" ").slice(0, 2).join(" ")} (Cap)`,
          val: Number(issuerPe.toFixed(2)),
          isIssuer: true,
        });
      }
      for (const p of summary.listed_peers || []) {
        const v = parseFloat(String(p.pe_ratio || "").replace(/,/g, ""));
        if (!Number.isNaN(v) && v > 0) {
          const shortName = String(p.company_name)
            .replace(/\bLimited\b/gi, "Ltd")
            .replace(/\(India\)/gi, "")
            .trim();
          items.push({
            name: shortName.length > 22 ? shortName.slice(0, 21) + "…" : shortName,
            val: Number(v.toFixed(2)),
            isIssuer: false,
          });
        }
      }
    } else {
      const issuerRonw = parseFloat(String(mMap["M-18"]?.display_value || "").replace(/[%x,]/g, ""));
      if (!Number.isNaN(issuerRonw) && issuerRonw > 0) {
        items.push({
          name: `${summary.deal.issuer_name.split(" ").slice(0, 2).join(" ")} (FY26)`,
          val: Number(issuerRonw.toFixed(2)),
          isIssuer: true,
        });
      }
      for (const p of summary.listed_peers || []) {
        const rawR = (p as any).ronw ?? (p as any).roe ?? "";
        const v = parseFloat(String(rawR).replace(/[%x,]/g, ""));
        if (!Number.isNaN(v) && v > 0) {
          const shortName = String(p.company_name)
            .replace(/\bLimited\b/gi, "Ltd")
            .replace(/\(India\)/gi, "")
            .trim();
          items.push({
            name: shortName.length > 22 ? shortName.slice(0, 21) + "…" : shortName,
            val: Number(v.toFixed(2)),
            isIssuer: false,
          });
        }
      }
    }
    return items.sort((a, b) => b.val - a.val);
  }, [summary.listed_peers, peerBench, summary.deal.issuer_name, peerMode, mMap]);

  // Chart 3 data (Anchor Mix vs Lock-In Overhang)
  const anchorAudit = summary.anchor_sebi_audit;
  const anchorMixData = useMemo(() => {
    if (!anchorAudit?.available || !anchorAudit.mix) return [];
    return [
      { name: "Domestic Mutual Funds", value: anchorAudit.mix.mf_cr, pct: anchorAudit.mix.mf_pct, color: "#7C4DFF" },
      { name: "Life Insurers & Pension", value: anchorAudit.mix.insurer_cr, pct: anchorAudit.mix.insurer_pct, color: "#EC691F" },
      { name: "FPIs & Other QIBs", value: anchorAudit.mix.fpi_other_cr, pct: anchorAudit.mix.fpi_other_pct, color: "#52526B" },
    ].filter((d) => d.value > 0);
  }, [anchorAudit]);

  const lockinBarData = useMemo(() => {
    if (!anchorAudit?.available || !anchorAudit.lockin_overhang) return [];
    const d30 = anchorAudit.lockin_overhang.day_30_tranche;
    const d90 = anchorAudit.lockin_overhang.day_90_tranche;
    return [
      { tranche: "Day 30 (50%)", fpi: d30.fpi_cr, domestic: d30.domestic_inst_cr },
      { tranche: "Day 90 (50%)", fpi: d90.fpi_cr, domestic: d90.domestic_inst_cr },
    ];
  }, [anchorAudit]);

  const latestSnapshotTs = useMemo(() => {
    const snaps = summary.documents
      .map((d) => d.retrieval_ts)
      .filter(Boolean)
      .sort()
      .reverse();
    return snaps[0] || `${summary.deal.as_of_date} (Filing Date)`;
  }, [summary.documents, summary.deal.as_of_date]);

  const tooltipStyle = {
    backgroundColor: "#181822",
    borderColor: "rgba(236, 105, 31, 0.45)",
    color: "#F4F4F7",
    fontSize: "12px",
    borderRadius: "10px",
    boxShadow: "0 14px 36px rgba(0,0,0,0.75)",
  };

  const flags = summary.forensic_radar?.flags || [];
  const deltas = summary.filing_deltas || [];
  const openEx = summary.exceptions.filter((e) => e.adjudication_status === "OPEN").length;

  // Executive 3-bullet Underwriting Snapshot synthesized from live metrics
  const snapshotBullets = useMemo(() => {
    const b1 = peerBench?.peer_median_pe
      ? `Valued at ${peerBench.issuer_pe}x Cap P/E (${peerBench.vs_median_pct! > 0 ? "+" : ""}${peerBench.vs_median_pct}% vs. ${peerBench.peer_median_pe}x peer median across ${peerBench.peer_count} listed peers).`
      : `Post-issue Market Cap of ₹${mMap["M-01"]?.display_value || "—"} Cr with EV/EBITDA at ${mMap["M-13"]?.display_value || "—"}.`;
    const b2 = `FY26 Revenue YoY at ${mMap["M-03"]?.display_value || "—"} with Restated PAT Margin at ${mMap["M-06"]?.display_value || "—"} and RoNW at ${mMap["M-18"]?.display_value || "—"}.`;
    const b3 =
      flags.length > 0
        ? `Top Diligence Flag: ${flags[0].title} (${flags[0].headline}) — click any card below to inspect highlighted PDF source.`
        : `All core cash conversion and working capital thresholds within normal operating bands.`;
    return [b1, b2, b3];
  }, [peerBench, mMap, flags]);

  // Price marker positions along slider
  const markerPos = (price: number) => {
    if (sliderMax <= sliderMin) return 50;
    return Math.min(97, Math.max(3, ((price - sliderMin) / (sliderMax - sliderMin)) * 100));
  };

  return (
    <div className="p-6 max-w-[1480px] mx-auto w-full space-y-6">
      {/* 7-Step IPO Lifecycle Progression Bar */}
      {summary.lifecycle_stages && summary.lifecycle_stages.length > 0 && (
        <div className="au-card rounded-2xl px-4 py-3 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">
            IPO Lifecycle Timeline
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {summary.lifecycle_stages.map((st, i) => {
              const curIdx = summary.lifecycle_stages!.findIndex((x) => x.code === summary.lifecycle_stage);
              const isCurrent = st.code === summary.lifecycle_stage;
              const isDone = curIdx >= 0 && i < curIdx;
              return (
                <button
                  key={st.code}
                  disabled={isReadOnly || !onAdvanceLifecycle}
                  onClick={() => onAdvanceLifecycle && onAdvanceLifecycle(st.code)}
                  className={`px-2.5 py-1 rounded-lg text-[10.5px] font-mono border transition-colors disabled:cursor-default ${
                    isCurrent
                      ? "bg-[#EC691F] border-[#EC691F] text-white font-bold shadow-[0_2px_10px_rgba(236,105,31,0.3)]"
                      : isDone
                      ? "bg-emerald-500/15 border-emerald-500/35 text-emerald-300"
                      : "bg-[#16161F] border-white/10 text-zinc-400 hover:border-white/25"
                  }`}
                >
                  {i + 1}. {st.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Executive Deal Hero Banner */}
      <div className="au-card rounded-2xl p-5 relative overflow-hidden">
        <div className="absolute top-0 inset-x-0 h-[2px] bg-gradient-to-r from-[#42265E] via-[#EC691F] to-[#42265E]" />
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2 max-w-3xl">
            <div className="flex flex-wrap items-center gap-2">
              <span className="px-2.5 py-0.5 rounded-md bg-[#42265E] border border-purple-400/25 text-[11px] font-bold text-white">
                Executive Deal Tear Sheet
              </span>
              <span className="px-2.5 py-0.5 rounded-md bg-[#181822] border border-white/10 text-[11px] font-mono text-zinc-300">
                {summary.deal.profile || "MAINBOARD"} · {summary.deal.current_version}
              </span>
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-md bg-[#181822] border border-white/10 text-[11px] font-mono text-zinc-400">
                <Clock className="w-3 h-3 text-[#EC691F]" /> Market Snapshot: {latestSnapshotTs.slice(0, 19).replace("T", " ")}
              </span>
            </div>

            <h1 className="text-2xl font-extrabold tracking-tight text-white">
              {summary.deal.issuer_name}
            </h1>

            {/* 3-Bullet Underwriting Snapshot */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 pt-1">
              {snapshotBullets.map((txt, idx) => (
                <div
                  key={idx}
                  className="px-3 py-2 rounded-xl bg-[#16161F] border border-white/[0.07] text-[11.5px] leading-relaxed text-zinc-300 flex items-start gap-2"
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full mt-1.5 shrink-0 ${
                      idx === 0 ? "bg-[#7C4DFF]" : idx === 1 ? "bg-emerald-400" : "bg-[#EC691F]"
                    }`}
                  />
                  <span>{txt}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <button
              onClick={onOpenCopilot}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#181822] hover:bg-[#222230] border border-[#EC691F]/50 text-[#FDBA8C] text-xs font-semibold transition-colors"
            >
              <Sparkles className="w-3.5 h-3.5 text-[#EC691F]" /> Ask the RHP
            </button>
            <button
              onClick={() => onOpenScreen(1)}
              className="px-4 py-2 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] text-white text-xs font-bold transition-colors shadow-[0_6px_24px_rgba(236,105,31,0.3)]"
            >
              Inspect PDF Lineage ({summary.metrics.length})
            </button>
            <button
              onClick={() => onOpenScreen(5)}
              className="px-3.5 py-2 rounded-xl bg-[#181822] hover:bg-[#222230] border border-white/10 text-zinc-200 text-xs font-semibold transition-colors"
            >
              IC Note Reader
            </button>
          </div>
        </div>
      </div>

      {/* 5 Executive KPI Cards with Micro-Sparklines */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-5 gap-4">
        <button onClick={() => onJumpToMetric("M-02")} className="au-card-interactive rounded-2xl p-4 text-left flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <span>Issue Size</span>
            <ExternalLink className="w-3 h-3 opacity-50" />
          </div>
          <div className="flex items-end justify-between gap-2">
            <div className="text-2xl font-extrabold font-mono text-white">
              ₹{mMap["M-02"]?.display_value || "—"} <span className="text-xs font-medium text-zinc-400">Cr</span>
            </div>
            {trajData.length >= 2 && (
              <div className="w-16 h-8 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={trajData}>
                    <Area type="monotone" dataKey="revenue_cr" stroke="#7C4DFF" fill="#7C4DFF" fillOpacity={0.2} strokeWidth={1.8} dot={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
          <div className="text-[11px] text-zinc-400 truncate">{mMap["M-02"]?.lineage_note || "Offer structure"}</div>
        </button>

        <button onClick={() => onJumpToMetric("M-01")} className="au-card-interactive rounded-2xl p-4 text-left flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <span>Post-Issue Mcap</span>
            <ExternalLink className="w-3 h-3 opacity-50" />
          </div>
          <div className="flex items-end justify-between gap-2">
            <div className="text-2xl font-extrabold font-mono text-white whitespace-nowrap tracking-tight">
              ₹{mMap["M-01"]?.display_value || "—"} <span className="text-xs font-medium text-zinc-400">Cr</span>
            </div>
            {trajData.length >= 2 && (
              <div className="w-16 h-8 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={trajData}>
                    <Area type="monotone" dataKey="pat_cr" stroke="#34D399" fill="#34D399" fillOpacity={0.2} strokeWidth={1.8} dot={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
          <div className="text-[11px] text-zinc-400">
            Bank &lt;1% Cap: <span className="font-mono font-semibold text-zinc-200">₹{mMap["M-15"]?.display_value || "—"} Cr</span>
          </div>
        </button>

        <button onClick={() => onJumpToMetric("M-09")} className="au-card-interactive rounded-2xl p-4 text-left flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <span>Cap Valuation (P/E)</span>
            <ExternalLink className="w-3 h-3 opacity-50" />
          </div>
          <div className="text-2xl font-extrabold font-mono text-[#EC691F]">{mMap["M-09"]?.display_value || "—"}</div>
          <div className="text-[11px]">
            {peerBench?.peer_median_pe ? (
              <span className={peerBench.vs_median_pct! < 0 ? "text-emerald-400 font-semibold" : "text-amber-300 font-semibold"}>
                {peerBench.vs_median_pct! > 0 ? "+" : ""}
                {peerBench.vs_median_pct}% vs. {peerBench.peer_median_pe}x Median
              </span>
            ) : (
              <span className="text-zinc-400">EV/EBITDA: {mMap["M-13"]?.display_value || "—"}</span>
            )}
          </div>
        </button>

        <button onClick={() => onJumpToMetric("M-21")} className="au-card-interactive rounded-2xl p-4 text-left flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <span>Cash Quality (OCF/PAT)</span>
            <ExternalLink className="w-3 h-3 opacity-50" />
          </div>
          <div className="flex items-end justify-between gap-2">
            <div
              className={`text-2xl font-extrabold font-mono ${
                String(mMap["M-21"]?.display_value || "").startsWith("-") ? "text-rose-400" : "text-emerald-400"
              }`}
            >
              {mMap["M-21"]?.display_value || "—"}
            </div>
            {trajData.length >= 2 && (
              <div className="w-16 h-8 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={trajData}>
                    <Area type="monotone" dataKey="ocf_cr" stroke="#EC691F" fill="#EC691F" fillOpacity={0.2} strokeWidth={1.8} dot={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
          <div className="text-[11px] text-zinc-400">
            Net Working Cap: <span className="font-mono font-semibold text-amber-300">{mMap["M-19"]?.display_value || "—"}</span>
          </div>
        </button>

        <button onClick={() => onOpenScreen(4)} className="au-card-interactive rounded-2xl p-4 text-left flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <span>Policy &amp; CME Gate</span>
            <ExternalLink className="w-3 h-3 opacity-50" />
          </div>
          <div className="flex items-center gap-2">
            {effectivePolicyStatus === "PASS" ? (
              <ShieldCheck className="w-6 h-6 text-emerald-400" />
            ) : (
              <ShieldAlert className={`w-6 h-6 ${effectivePolicyStatus === "FAIL" ? "text-rose-400" : "text-amber-400"}`} />
            )}
            <span
              className={`text-xl font-extrabold font-mono ${
                effectivePolicyStatus === "PASS"
                  ? "text-emerald-400"
                  : effectivePolicyStatus === "FAIL"
                  ? "text-rose-400"
                  : "text-amber-300"
              }`}
            >
              {effectivePolicyStatus}
            </span>
          </div>
          <div className="text-[11px] text-zinc-400">
            {openEx} open exception(s) · {summary.audit_chain.total} SHA-256 logs
          </div>
        </button>
      </div>

      {/* Bento Row 1: Forensic Red-Flag Radar (7) + DRHP->RHP Filing Drift (5) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-7 au-card rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center">
                <AlertTriangle className="w-4 h-4 text-rose-400" />
              </div>
              <div>
                <h2 className="text-sm font-bold text-white">Proactive Forensic Red-Flag Radar</h2>
                <p className="text-[11px] text-zinc-400">Deterministic anomalies distilled from verified SQLite metrics</p>
              </div>
            </div>
            <div className="flex items-center gap-1.5 text-[11px] font-mono">
              <span className="px-2.5 py-0.5 rounded-md bg-rose-500/15 border border-rose-500/30 text-rose-300 font-bold">
                {summary.forensic_radar?.high_count || 0} HIGH
              </span>
              <span className="px-2.5 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/30 text-amber-300 font-bold">
                {summary.forensic_radar?.medium_count || 0} MED
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {flags.map((fl) => {
              const accentBorder =
                fl.severity === "HIGH"
                  ? "border-l-rose-500"
                  : fl.severity === "MEDIUM"
                  ? "border-l-[#EC691F]"
                  : "border-l-[#7C4DFF]";
              return (
                <button
                  key={fl.flag_id}
                  onClick={() => onJumpToMetric(fl.metric_code)}
                  className={`text-left p-3.5 rounded-xl bg-[#16161F] hover:bg-[#1E1E2A] border border-white/[0.08] border-l-[3px] ${accentBorder} transition-all flex flex-col justify-between gap-2`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-xs font-bold text-white leading-snug">{fl.title}</span>
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold shrink-0 ${
                        fl.severity === "HIGH"
                          ? "bg-rose-500/20 text-rose-300"
                          : fl.severity === "MEDIUM"
                          ? "bg-[#EC691F]/20 text-[#FDBA8C]"
                          : "bg-[#42265E] text-zinc-200"
                      }`}
                    >
                      {fl.severity}
                    </span>
                  </div>
                  <div className="text-xs font-mono font-bold text-[#FDBA8C]">{fl.headline}</div>
                  <p className="text-[11px] leading-relaxed text-zinc-400">{fl.detail}</p>
                  <div className="flex items-center justify-between text-[10.5px] font-mono pt-1 border-t border-white/[0.07] text-zinc-400">
                    <span className="truncate">{fl.citation}</span>
                    <span className="inline-flex items-center gap-1 text-[#EC691F] font-semibold shrink-0">
                      Verify PDF <ExternalLink className="w-2.5 h-2.5" />
                    </span>
                  </div>
                </button>
              );
            })}
            {flags.length === 0 && (
              <div className="col-span-2 py-8 text-center text-xs text-zinc-400">
                No forensic red flags triggered on this filing.
              </div>
            )}
          </div>
        </div>

        {/* Cross-Filing Drift: DRHP -> RHP */}
        <div className="lg:col-span-5 au-card rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-xl bg-[#42265E]/80 border border-purple-400/25 flex items-center justify-center">
                <GitCompare className="w-4 h-4 text-[#EC691F]" />
              </div>
              <div>
                <h2 className="text-sm font-bold text-white">Filing Drift: DRHP → RHP</h2>
                <p className="text-[11px] text-zinc-400">Silent cross-filing revisions caught automatically</p>
              </div>
            </div>
            <span className="px-2.5 py-0.5 rounded-md bg-[#181822] border border-white/10 text-[11px] font-mono text-zinc-300">
              {deltas.length} delta(s)
            </span>
          </div>

          {deltas.length > 0 ? (
            <div className="space-y-3">
              {deltas.map((d) => {
                const mag = Math.min(100, Math.abs(d.pct_change || 0));
                return (
                  <div
                    key={`${d.field_name}-${d.period}`}
                    className="p-3.5 rounded-xl bg-[#16161F] border border-white/[0.08] space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold text-white">{d.label}</span>
                      {d.pct_change !== null ? (
                        <span
                          className={`inline-flex items-center gap-0.5 px-2 py-0.5 rounded-md text-[11px] font-mono font-bold ${
                            d.direction === "DOWN"
                              ? "bg-rose-500/20 text-rose-300 border border-rose-500/30"
                              : "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                          }`}
                        >
                          {d.direction === "DOWN" ? (
                            <ArrowDownRight className="w-3 h-3" />
                          ) : (
                            <ArrowUpRight className="w-3 h-3" />
                          )}
                          {d.pct_change > 0 ? "+" : ""}
                          {d.pct_change}%
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-md text-[10px] font-mono bg-[#42265E] text-white">
                          UPDATED
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-2 text-xs font-mono">
                      <span className="line-through text-zinc-500">{d.drhp_display}</span>
                      <span className="text-[#EC691F]">→</span>
                      <span className="font-bold text-white">{d.rhp_display}</span>
                    </div>

                    {d.pct_change !== null && (
                      <div className="w-full h-1.5 rounded-full bg-[#09090D] overflow-hidden">
                        <div
                          className={`h-full rounded-full ${d.direction === "DOWN" ? "bg-rose-500" : "bg-emerald-400"}`}
                          style={{ width: `${Math.max(12, mag)}%` }}
                        />
                      </div>
                    )}

                    <p className="text-[11px] text-zinc-400">{d.commentary}</p>
                    <div className="text-[10px] font-mono text-zinc-500">
                      {d.drhp_citation} → {d.rhp_citation}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="p-8 rounded-xl border border-dashed border-white/10 text-center text-xs text-zinc-400">
              Upload both DRHP and final RHP to activate cross-filing revision diffs.
            </div>
          )}
        </div>
      </div>

      {/* Bento Row 2: 3 Interactive Recharts Visualizations with Mode Toggles */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Chart 1: Financial Trajectory (₹ Cr vs Margins %) */}
        <div className="lg:col-span-4 au-card rounded-2xl p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-[#EC691F]" />
              {trajMode === "CR" ? "Revenue, PAT & OCF (₹ Cr)" : "PAT & OCF Margin (% Rev)"}
            </h3>
            <div className="flex items-center rounded-lg bg-[#09090D] p-0.5 border border-white/10 text-[10px] font-mono">
              <button
                onClick={() => setTrajMode("CR")}
                className={`px-2 py-0.5 rounded-md transition-colors ${
                  trajMode === "CR" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                }`}
              >
                ₹ Cr
              </button>
              <button
                onClick={() => setTrajMode("MARGIN")}
                className={`px-2 py-0.5 rounded-md transition-colors ${
                  trajMode === "MARGIN" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                }`}
              >
                % Rev
              </button>
            </div>
          </div>
          <div className="h-64 w-full">
            {trajData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                {trajMode === "CR" ? (
                  <BarChart data={trajData} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.07)" />
                    <XAxis dataKey="period" tick={{ fill: "#A1A1AA", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <YAxis tick={{ fill: "#71717A", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v: any) => [`₹${Number(v).toFixed(2)} Cr`, ""]} />
                    <Legend wrapperStyle={{ fontSize: "11px" }} />
                    <ReferenceLine y={0} stroke="#52525B" />
                    <Bar dataKey="revenue_cr" name="Revenue" fill="#6E3EA8" radius={[5, 5, 0, 0]} />
                    <Bar dataKey="pat_cr" name="Restated PAT" fill="#34D399" radius={[5, 5, 0, 0]} />
                    <Bar dataKey="ocf_cr" name="Operating CF" fill="#EC691F" radius={[5, 5, 0, 0]} />
                  </BarChart>
                ) : (
                  <BarChart data={trajData} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.07)" />
                    <XAxis dataKey="period" tick={{ fill: "#A1A1AA", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <YAxis tick={{ fill: "#71717A", fontSize: 11 }} unit="%" axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v: any) => [`${Number(v).toFixed(2)}%`, ""]} />
                    <Legend wrapperStyle={{ fontSize: "11px" }} />
                    <ReferenceLine y={0} stroke="#52525B" />
                    <Bar dataKey="pat_margin" name="PAT Margin %" fill="#34D399" radius={[5, 5, 0, 0]} />
                    <Bar dataKey="ocf_margin" name="OCF / Revenue %" fill="#EC691F" radius={[5, 5, 0, 0]} />
                  </BarChart>
                )}
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-zinc-400">Financial trajectory unavailable</div>
            )}
          </div>
        </div>

        {/* Chart 2: Listed Peer Valuation (P/E vs RoNW %) */}
        <div className="lg:col-span-4 au-card rounded-2xl p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-white">
              {peerMode === "PE" ? "Peer Valuation (P/E)" : "Peer Return on Net Worth"}
            </h3>
            <div className="flex items-center gap-1.5">
              {peerMode === "PE" && peerBench?.peer_median_pe && (
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-[#EC691F]/15 border border-[#EC691F]/35 text-[#FDBA8C]">
                  Med {peerBench.peer_median_pe}x
                </span>
              )}
              <div className="flex items-center rounded-lg bg-[#09090D] p-0.5 border border-white/10 text-[10px] font-mono">
                <button
                  onClick={() => setPeerMode("PE")}
                  className={`px-2 py-0.5 rounded-md transition-colors ${
                    peerMode === "PE" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                  }`}
                >
                  P/E
                </button>
                <button
                  onClick={() => setPeerMode("RONW")}
                  className={`px-2 py-0.5 rounded-md transition-colors ${
                    peerMode === "RONW" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                  }`}
                >
                  RoNW
                </button>
              </div>
            </div>
          </div>
          <div className="h-64 w-full">
            {peerChartData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={peerChartData} layout="vertical" margin={{ top: 8, right: 18, left: 6, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.07)" horizontal={false} />
                  <XAxis
                    type="number"
                    tick={{ fill: "#71717A", fontSize: 11 }}
                    unit={peerMode === "PE" ? "x" : "%"}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis type="category" dataKey="name" width={128} tick={{ fill: "#D4D4D8", fontSize: 10.5 }} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    formatter={(v: any) => [
                      peerMode === "PE" ? `${Number(v).toFixed(2)}x` : `${Number(v).toFixed(2)}%`,
                      peerMode === "PE" ? "P/E Multiple" : "RoNW (%)",
                    ]}
                  />
                  {peerMode === "PE" && peerBench?.peer_median_pe && (
                    <ReferenceLine x={peerBench.peer_median_pe} stroke="#FBBF24" strokeDasharray="4 4" strokeWidth={1.5} />
                  )}
                  <Bar dataKey="val" radius={[0, 6, 6, 0]} barSize={20}>
                    {peerChartData.map((entry, idx) => (
                      <Cell key={idx} fill={entry.isIssuer ? "#EC691F" : "#6E3EA8"} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-zinc-400">
                No peer {peerMode === "PE" ? "P/E" : "RoNW"} values extracted
              </div>
            )}
          </div>
        </div>

        {/* Chart 3: Anchor Book Mix vs Lock-In Unlock Timeline */}
        <div className="lg:col-span-4 au-card rounded-2xl p-5 flex flex-col justify-between space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-2">
              <Layers className="w-4 h-4 text-[#EC691F]" />
              {anchorMode === "MIX" ? "Anchor Book (SEBI Nov 2025)" : "30d / 90d Lock-In Overhang"}
            </h3>
            <div className="flex items-center rounded-lg bg-[#09090D] p-0.5 border border-white/10 text-[10px] font-mono">
              <button
                onClick={() => setAnchorMode("MIX")}
                className={`px-2 py-0.5 rounded-md transition-colors ${
                  anchorMode === "MIX" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                }`}
              >
                Mix
              </button>
              <button
                onClick={() => setAnchorMode("LOCKIN")}
                className={`px-2 py-0.5 rounded-md transition-colors ${
                  anchorMode === "LOCKIN" ? "bg-[#EC691F] text-white font-bold" : "text-zinc-400 hover:text-white"
                }`}
              >
                Lock-In
              </button>
            </div>
          </div>

          {anchorAudit?.available && anchorMixData.length > 0 ? (
            <>
              <div className="h-40 w-full relative">
                {anchorMode === "MIX" ? (
                  <>
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          data={anchorMixData}
                          dataKey="value"
                          nameKey="name"
                          innerRadius={44}
                          outerRadius={66}
                          paddingAngle={3}
                          stroke="none"
                        >
                          {anchorMixData.map((e, i) => (
                            <Cell key={i} fill={e.color} />
                          ))}
                        </Pie>
                        <Tooltip
                          contentStyle={tooltipStyle}
                          formatter={(v: any, _n: any, item: any) => [`₹${v} Cr (${item.payload.pct}%)`, item.payload.name]}
                        />
                      </PieChart>
                    </ResponsiveContainer>
                    <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                      <span className="text-sm font-extrabold font-mono text-white">₹{anchorAudit.total_amount_cr}</span>
                      <span className="text-[10px] font-mono text-zinc-400">Cr Book</span>
                    </div>
                  </>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={lockinBarData} margin={{ top: 8, right: 8, left: -14, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.07)" />
                      <XAxis dataKey="tranche" tick={{ fill: "#A1A1AA", fontSize: 10.5 }} axisLine={false} tickLine={false} />
                      <YAxis tick={{ fill: "#71717A", fontSize: 10.5 }} axisLine={false} tickLine={false} />
                      <Tooltip contentStyle={tooltipStyle} formatter={(v: any) => [`₹${Number(v).toFixed(2)} Cr`, ""]} />
                      <Bar dataKey="domestic" name="Domestic MFs/Ins" stackId="a" fill="#6E3EA8" radius={[0, 0, 4, 4]} />
                      <Bar dataKey="fpi" name="FPI Supply Unlock" stackId="a" fill="#EC691F" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>

              <div className="space-y-2 text-[11px]">
                <div className="flex flex-wrap gap-1.5 font-mono">
                  <span className="px-2 py-0.5 rounded-md bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
                    MF {anchorAudit.mix?.mf_pct}% (≥33.3% {anchorAudit.sebi_nov2025_checks?.mf_floor_33_33.status})
                  </span>
                  <span className="px-2 py-0.5 rounded-md bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
                    Ins {anchorAudit.mix?.insurer_pct}% (≥6.67% {anchorAudit.sebi_nov2025_checks?.insurer_pension_floor_6_67.status})
                  </span>
                </div>

                {anchorAudit.lockin_overhang && (
                  <div className="p-2.5 rounded-xl bg-[#16161F] border border-white/[0.08] text-[10.5px] font-mono space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Day-30 FPI Supply Unlock</span>
                      <span className="font-bold text-[#EC691F]">
                        ₹{anchorAudit.lockin_overhang.day_30_tranche.fpi_cr} Cr
                      </span>
                    </div>
                    <div className="text-zinc-500">
                      SEBI ₹5 Cr Floor: {anchorAudit.sebi_nov2025_checks?.min_ticket_5cr_audit.rows_below_5cr}/
                      {anchorAudit.investor_rows} scheme rows &lt;₹5 Cr
                    </div>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center text-xs text-zinc-400">
              Anchor Intimation Letter not uploaded for this deal.
            </div>
          )}
        </div>
      </div>

      {/* Bento Row 3: Interactive Price Band & Listing Stress-Test Console with Visual Marker Track */}
      {simMetrics && (
        <div className="au-card rounded-2xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-xl bg-[#EC691F]/15 border border-[#EC691F]/35 flex items-center justify-center">
                <Sliders className="w-4 h-4 text-[#EC691F]" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-white">Interactive Price Band &amp; Listing Stress-Test Console</h3>
                <p className="text-[11px] text-zinc-400">
                  Stress-test valuation multiples, Bank &lt;1% holding ceiling, and AU 5% Stop-Loss across Floor, Cap, and listing prices.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono">
              {[
                sens?.floor_price ? { label: `Floor ₹${sens.floor_price}`, val: sens.floor_price } : null,
                { label: `Cap ₹${baseCap}`, val: baseCap },
                { label: "+15% Listing", val: Math.round(baseCap * 1.15) },
                { label: "-10% Drawdown", val: Math.round(baseCap * 0.9) },
              ]
                .filter(Boolean)
                .map((btn: any) => (
                  <button
                    key={btn.label}
                    onClick={() => setSimPrice(btn.val)}
                    className={`px-3 py-1 rounded-lg border transition-colors ${
                      simPrice === btn.val
                        ? "bg-[#EC691F] border-[#EC691F] text-white font-bold shadow-[0_0_16px_rgba(236,105,31,0.35)]"
                        : "bg-[#181822] border-white/10 text-zinc-300 hover:border-[#EC691F]/50"
                    }`}
                  >
                    {btn.label}
                  </button>
                ))}
            </div>
          </div>

          {/* Slider + Visual Price Marker Track */}
          <div className="space-y-1.5">
            <div className="flex items-center gap-4">
              <span className="text-xs font-mono font-semibold text-zinc-400 w-14">₹{sliderMin}</span>
              <div className="flex-1 space-y-1.5">
                <input
                  type="range"
                  min={sliderMin}
                  max={sliderMax}
                  step={1}
                  value={simPrice}
                  onChange={(e) => setSimPrice(Number(e.target.value))}
                  className="w-full au-slider"
                />
                <div className="relative h-4 text-[9.5px] font-mono text-zinc-400 select-none">
                  {sens?.floor_price && (
                    <span
                      style={{ left: `${markerPos(sens.floor_price)}%` }}
                      className="absolute -translate-x-1/2 text-zinc-300"
                    >
                      ▲ Floor ₹{sens.floor_price}
                    </span>
                  )}
                  <span
                    style={{ left: `${markerPos(baseCap)}%` }}
                    className="absolute -translate-x-1/2 text-[#EC691F] font-bold"
                  >
                    ▲ Cap ₹{baseCap}
                  </span>
                </div>
              </div>
              <span className="text-xs font-mono font-semibold text-zinc-400 w-14 text-right">₹{sliderMax}</span>
              <div className="px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-[#42265E] to-[#EC691F] text-white font-mono text-sm font-extrabold min-w-[134px] text-center shadow-lg">
                ₹{simPrice}{" "}
                <span className="text-[10.5px] font-medium opacity-90">
                  ({simMetrics.vsCapPct >= 0 ? "+" : ""}
                  {simMetrics.vsCapPct.toFixed(1)}%)
                </span>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 font-mono">
            {[
              { lbl: "Market Cap", val: `₹${simMetrics.mcapCr.toFixed(2)} Cr`, accent: "text-white" },
              { lbl: "FY26 P/E", val: simMetrics.pe ? `${simMetrics.pe.toFixed(2)}x` : "NM", accent: "text-[#EC691F]" },
              { lbl: "FY26 P/B", val: simMetrics.pb ? `${simMetrics.pb.toFixed(2)}x` : "N/A", accent: "text-white" },
              { lbl: "EV / EBITDA", val: Math.abs(simPrice - baseCap) < 0.001 && mMap["M-13"]?.display_value ? mMap["M-13"].display_value : (simMetrics.evEbitda ? `${simMetrics.evEbitda.toFixed(2)}x` : "N/A"), accent: "text-white" },
              { lbl: "Bank <1% Ceiling", val: `₹${simMetrics.bank1PctCr.toFixed(2)} Cr`, accent: "text-purple-300" },
              { lbl: "5% Stop-Loss", val: `₹${simMetrics.stopLossPrice.toFixed(2)}`, accent: "text-amber-300" },
            ].map((item) => (
              <div key={item.lbl} className="p-3 rounded-xl bg-[#16161F] border border-white/[0.08]">
                <div className="text-[10px] font-sans uppercase tracking-wider text-zinc-400">{item.lbl}</div>
                <div className={`text-base font-extrabold mt-1 ${item.accent}`}>{item.val}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Institutional Governance Row: Selling Shareholder WACA & Verified Board Roster */}
      {(() => {
        const BAD_SELLER_RE = /(first public offering|investments in equity|reasonable inquiries|proposed to be listed|book running|lead manager|registrar|kfin technologies|red herring prospectus|equity shares offered)/i;
        const rawSellers = summary.selling_shareholders || [];
        const validSellers = rawSellers.filter(
          (sh) =>
            sh.shareholder_name &&
            sh.shareholder_name.trim().length >= 3 &&
            sh.shareholder_name.trim().length <= 75 &&
            !BAD_SELLER_RE.test(sh.shareholder_name)
        );
        const filteredCount = rawSellers.length - validSellers.length;
        const hasBoard = Boolean(summary.board_directors && summary.board_directors.length > 0);
        if (rawSellers.length === 0 && !hasBoard) return null;
        return (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {rawSellers.length > 0 && (
              <div className="lg:col-span-6 au-card rounded-2xl p-5 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-white">Selling Shareholder WACA &amp; Exit Multiples</h3>
                    <p className="text-[11px] text-zinc-400">Extracted from RHP / Price Band Ad — surfaces OFS exit windfalls</p>
                  </div>
                  <span
                    className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold whitespace-nowrap ${
                      validSellers.length > 0
                        ? "bg-[#42265E] text-white"
                        : "bg-amber-500/20 border border-amber-500/40 text-amber-300"
                    }`}
                  >
                    {validSellers.length > 0 ? `${validSellers.length} Sellers` : "Needs Review"}
                  </span>
                </div>
                {validSellers.length === 0 ? (
                  <div className="p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 leading-relaxed">
                    <b>Table needs source verification:</b> Automated extraction captured {filteredCount} non-shareholder prospectus line(s) (paragraphs/headings/service providers). These rows are hidden to prevent displaying invalid exit multiples — please verify Selling Shareholder WACA directly against the RHP Cover Page / Price Band Advertisement.
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-white/10 text-[10px] font-mono uppercase text-zinc-400">
                          <th className="py-1.5 text-left">Shareholder</th>
                          <th className="py-1.5 text-left">Category</th>
                          <th className="py-1.5 text-right">Shares</th>
                          <th className="py-1.5 text-right">WACA (₹)</th>
                          <th className="py-1.5 text-right">Exit @ Cap</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.06]">
                        {validSellers.map((sh) => {
                          const isWindfall =
                            sh.waca_display === "Nil" ||
                            (sh.exit_multiple_numeric !== null && parseFloat(sh.exit_multiple_numeric) >= 20);
                          return (
                            <tr key={sh.id} className="hover:bg-[#16161F]">
                              <td className="py-1.5 pr-2 text-zinc-200 font-medium">{sh.shareholder_name}</td>
                              <td className="py-1.5 pr-2 text-zinc-400 text-[11px]">{sh.category}</td>
                              <td className="py-1.5 text-right font-mono text-zinc-300">
                                {sh.shares_offered ? sh.shares_offered.toLocaleString("en-IN") : "—"}
                              </td>
                              <td className="py-1.5 text-right font-mono text-zinc-200">{sh.waca_display}</td>
                              <td className="py-1.5 text-right font-mono">
                                <span
                                  className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                                    isWindfall
                                      ? "bg-amber-500/20 text-amber-300 border border-amber-500/35"
                                      : "bg-[#16161F] text-zinc-300"
                                  }`}
                                >
                                  {sh.exit_multiple_display}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    {filteredCount > 0 && (
                      <div className="mt-2 text-[10px] font-mono text-amber-300">
                        Note: {filteredCount} malformed non-shareholder row(s) hidden pending source review.
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

          {summary.board_directors && summary.board_directors.length > 0 && (
            <div className="lg:col-span-6 au-card rounded-2xl p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-bold text-white">Verified Board of Directors Roster</h3>
                  <p className="text-[11px] text-zinc-400">Exact RHP Our Management designations (prevents role swaps)</p>
                </div>
                <span className="px-2 py-0.5 rounded bg-[#42265E] text-[10px] font-mono text-white">
                  {summary.board_directors.length} Directors
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-white/10 text-[10px] font-mono uppercase text-zinc-400">
                      <th className="py-1.5 text-left">Director</th>
                      <th className="py-1.5 text-left">RHP Designation</th>
                      <th className="py-1.5 text-left">Category</th>
                      <th className="py-1.5 text-right">Page</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06]">
                    {summary.board_directors.map((d) => {
                      const catCls =
                        d.category === "Independent"
                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                          : d.category === "Executive"
                          ? "bg-[#EC691F]/15 text-[#FDBA8C] border-[#EC691F]/35"
                          : d.category === "Nominee"
                          ? "bg-purple-500/15 text-purple-300 border-purple-500/30"
                          : "bg-zinc-500/15 text-zinc-300 border-zinc-500/30";
                      return (
                        <tr key={d.id} className="hover:bg-[#16161F]">
                          <td className="py-1.5 pr-2 text-zinc-200 font-medium">{d.director_name}</td>
                          <td className="py-1.5 pr-2 text-zinc-400 text-[11px]">{d.designation}</td>
                          <td className="py-1.5 pr-2">
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${catCls}`}>
                              {d.category}
                            </span>
                          </td>
                          <td className="py-1.5 text-right font-mono text-zinc-400">p.{d.pdf_page || "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
        );
      })()}
    </div>
  );
};
