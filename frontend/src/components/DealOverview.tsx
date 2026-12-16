import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  ExternalLink,
  GitCompare,
  Layers,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  TrendingUp,
} from "lucide-react";
import {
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
  isDark: boolean;
  onJumpToMetric: (metricCode: string) => void;
  onOpenScreen: (screen: 0 | 1 | 2 | 3 | 4 | 5) => void;
}

export const DealOverview: React.FC<DealOverviewProps> = ({
  summary,
  isDark,
  onJumpToMetric,
  onOpenScreen,
}) => {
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

  // Real-time valuation sensitivity calculations (matches Excel formulas)
  const simMetrics = useMemo(() => {
    if (!sens || !sens.post_shares || simPrice <= 0) return null;
    const mcapCr = (sens.post_shares * simPrice) / 1e7;
    const issueCr = sens.offer_shares ? (sens.offer_shares * simPrice) / 1e7 : null;
    const pe = sens.eps_fy26 && sens.eps_fy26 > 0 ? simPrice / sens.eps_fy26 : null;
    const pb = sens.nav_fy26 && sens.nav_fy26 > 0 ? simPrice / sens.nav_fy26 : null;
    const evCr = mcapCr + sens.debt_fy26_cr - sens.cash_fy26_cr;
    const evEbitda = sens.ebitda_fy26_cr && sens.ebitda_fy26_cr > 0 ? evCr / sens.ebitda_fy26_cr : null;
    const bank1PctCr = mcapCr * 0.01;
    const stopLossPrice = simPrice * 0.95;
    const vsCapPct = baseCap > 0 ? ((simPrice - baseCap) / baseCap) * 100 : 0;
    return { mcapCr, issueCr, pe, pb, evEbitda, bank1PctCr, stopLossPrice, vsCapPct };
  }, [sens, simPrice, baseCap]);

  // Chart 1: Financial Trajectory
  const trajData = useMemo(
    () =>
      (summary.financial_trajectory || []).filter(
        (pt) => pt.revenue_cr !== null || pt.pat_cr !== null || pt.ocf_cr !== null
      ),
    [summary.financial_trajectory]
  );

  // Chart 2: Peer Valuation P/E
  const peerChartData = useMemo(() => {
    const items: Array<{ name: string; pe: number; isIssuer: boolean }> = [];
    const issuerPe = summary.forensic_radar?.peer_benchmark?.issuer_pe;
    if (issuerPe && issuerPe > 0) {
      items.push({
        name: `${summary.deal.issuer_name.split(" ").slice(0, 2).join(" ")} (Cap)`,
        pe: Number(issuerPe.toFixed(2)),
        isIssuer: true,
      });
    }
    for (const p of summary.listed_peers || []) {
      const val = parseFloat(String(p.pe_ratio || "").replace(/,/g, ""));
      if (!Number.isNaN(val) && val > 0) {
        const shortName = String(p.company_name)
          .replace(/\bLimited\b/gi, "Ltd")
          .replace(/\(India\)/gi, "")
          .trim();
        items.push({
          name: shortName.length > 22 ? shortName.slice(0, 21) + "…" : shortName,
          pe: Number(val.toFixed(2)),
          isIssuer: false,
        });
      }
    }
    return items.sort((a, b) => b.pe - a.pe);
  }, [summary.listed_peers, summary.forensic_radar, summary.deal.issuer_name]);

  // Chart 3: Anchor Mix Donut
  const anchorAudit = summary.anchor_sebi_audit;
  const anchorMixData = useMemo(() => {
    if (!anchorAudit?.available || !anchorAudit.mix) return [];
    return [
      { name: "Domestic Mutual Funds", value: anchorAudit.mix.mf_cr, pct: anchorAudit.mix.mf_pct, color: "#6B1D57" },
      { name: "Life Insurers & Pension", value: anchorAudit.mix.insurer_cr, pct: anchorAudit.mix.insurer_pct, color: "#D97706" },
      { name: "FPIs & Other QIBs", value: anchorAudit.mix.fpi_other_cr, pct: anchorAudit.mix.fpi_other_pct, color: "#64748B" },
    ].filter((d) => d.value > 0);
  }, [anchorAudit]);

  const cardBg = isDark
    ? "bg-[#111827] border-slate-800 text-slate-100"
    : "bg-white border-slate-200 text-slate-900 shadow-sm";
  const subBg = isDark ? "bg-slate-900/70 border-slate-800" : "bg-slate-50 border-slate-200";
  const muted = isDark ? "text-slate-400" : "text-slate-500";
  const gridStroke = isDark ? "#1E293B" : "#E2E8F0";
  const axisColor = isDark ? "#94A3B8" : "#64748B";
  const tooltipStyle = isDark
    ? { backgroundColor: "#0F172A", borderColor: "#334155", color: "#F8FAFC", fontSize: "12px", borderRadius: "8px" }
    : { backgroundColor: "#FFFFFF", borderColor: "#CBD5E1", color: "#0F172A", fontSize: "12px", borderRadius: "8px" };

  const peerBench = summary.forensic_radar?.peer_benchmark;
  const flags = summary.forensic_radar?.flags || [];
  const deltas = summary.filing_deltas || [];
  const openEx = summary.exceptions.filter((e) => e.adjudication_status === "OPEN").length;

  return (
    <div className="p-5 max-w-[1440px] mx-auto w-full space-y-5">
      {/* Executive Header Strip */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded bg-[#6B1D57]/15 text-[#6B1D57] dark:text-fuchsia-300 border border-[#6B1D57]/30">
              Executive Deal Tear Sheet
            </span>
            <span className={`text-xs font-mono ${muted}`}>
              As-Of {summary.deal.as_of_date} · {summary.deal.profile || "MAINBOARD"}
            </span>
          </div>
          <h1 className="text-xl font-bold tracking-tight mt-1">{summary.deal.issuer_name}</h1>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => onOpenScreen(1)}
            className="px-3 py-1.5 rounded-md text-xs font-semibold bg-[#6B1D57] hover:bg-[#581647] text-white transition-colors"
          >
            Inspect PDF Lineage ({summary.metrics.length} Metrics)
          </button>
          <button
            onClick={() => onOpenScreen(5)}
            className={`px-3 py-1.5 rounded-md text-xs font-semibold border transition-colors ${
              isDark ? "bg-slate-800 border-slate-700 hover:bg-slate-700 text-slate-100" : "bg-white border-slate-300 hover:bg-slate-50 text-slate-800"
            }`}
          >
            Read 10-Section IC Note
          </button>
        </div>
      </div>

      {/* 5-Card Executive KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
        <button onClick={() => onJumpToMetric("M-02")} className={`text-left p-4 rounded-xl border transition hover:border-[#6B1D57] ${cardBg}`}>
          <div className={`text-[11px] font-medium uppercase tracking-wider ${muted}`}>Issue Size</div>
          <div className="text-xl font-bold font-mono mt-1">
            ₹{mMap["M-02"]?.display_value || "—"} <span className="text-xs font-normal">Cr</span>
          </div>
          <div className={`text-[11px] mt-1 truncate ${muted}`}>{mMap["M-02"]?.lineage_note || "Offer structure"}</div>
        </button>

        <button onClick={() => onJumpToMetric("M-01")} className={`text-left p-4 rounded-xl border transition hover:border-[#6B1D57] ${cardBg}`}>
          <div className={`text-[11px] font-medium uppercase tracking-wider ${muted}`}>Post-Issue Market Cap</div>
          <div className="text-xl font-bold font-mono mt-1">
            ₹{mMap["M-01"]?.display_value || "—"} <span className="text-xs font-normal">Cr</span>
          </div>
          <div className={`text-[11px] mt-1 ${muted}`}>
            1% Bank Ceiling: <span className="font-mono font-semibold">₹{mMap["M-15"]?.display_value || "—"} Cr</span>
          </div>
        </button>

        <button onClick={() => onJumpToMetric("M-09")} className={`text-left p-4 rounded-xl border transition hover:border-[#6B1D57] ${cardBg}`}>
          <div className={`text-[11px] font-medium uppercase tracking-wider ${muted}`}>Valuation @ Cap P/E</div>
          <div className="text-xl font-bold font-mono mt-1">{mMap["M-09"]?.display_value || "—"}</div>
          <div className={`text-[11px] mt-1`}>
            {peerBench?.peer_median_pe ? (
              <span className={peerBench.vs_median_pct! < 0 ? "text-emerald-600 dark:text-emerald-400 font-medium" : "text-amber-600 dark:text-amber-400 font-medium"}>
                {peerBench.vs_median_pct! > 0 ? "+" : ""}
                {peerBench.vs_median_pct}% vs. {peerBench.peer_median_pe}x Peer Median
              </span>
            ) : (
              <span className={muted}>EV/EBITDA: {mMap["M-13"]?.display_value || "—"}</span>
            )}
          </div>
        </button>

        <button onClick={() => onJumpToMetric("M-21")} className={`text-left p-4 rounded-xl border transition hover:border-[#6B1D57] ${cardBg}`}>
          <div className={`text-[11px] font-medium uppercase tracking-wider ${muted}`}>Cash Conversion (OCF/PAT)</div>
          <div
            className={`text-xl font-bold font-mono mt-1 ${
              String(mMap["M-21"]?.display_value || "").startsWith("-")
                ? "text-rose-600 dark:text-rose-400"
                : "text-emerald-600 dark:text-emerald-400"
            }`}
          >
            {mMap["M-21"]?.display_value || "—"}
          </div>
          <div className={`text-[11px] mt-1 ${muted}`}>
            Working Capital: <span className="font-mono font-semibold">{mMap["M-19"]?.display_value || "—"}</span>
          </div>
        </button>

        <button onClick={() => onOpenScreen(4)} className={`text-left p-4 rounded-xl border transition hover:border-[#6B1D57] ${cardBg}`}>
          <div className={`text-[11px] font-medium uppercase tracking-wider ${muted}`}>Policy &amp; CME Gate</div>
          <div className="flex items-center gap-2 mt-1">
            {summary.deal.overall_policy_status === "PASS" ? (
              <ShieldCheck className="w-5 h-5 text-emerald-500" />
            ) : (
              <ShieldAlert className="w-5 h-5 text-rose-500" />
            )}
            <span
              className={`text-lg font-bold font-mono ${
                summary.deal.overall_policy_status === "PASS"
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-rose-600 dark:text-rose-400"
              }`}
            >
              {summary.deal.overall_policy_status}
            </span>
          </div>
          <div className={`text-[11px] mt-1 ${muted}`}>
            {openEx} open exception(s) · Parity {summary.parity_summary.passed}/{summary.parity_summary.total}
          </div>
        </button>
      </div>

      {/* Row 2: Forensic Red-Flag Radar + Filing Drift (DRHP -> RHP) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className={`lg:col-span-7 rounded-xl border p-4 space-y-3 ${cardBg}`}>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-rose-500" />
              <h2 className="text-sm font-bold">Proactive Forensic Red-Flag Radar</h2>
            </div>
            <div className="flex items-center gap-1.5 text-[11px] font-mono">
              <span className="px-2 py-0.5 rounded bg-rose-500/15 text-rose-600 dark:text-rose-300 font-semibold">
                {summary.forensic_radar?.high_count || 0} HIGH
              </span>
              <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300 font-semibold">
                {summary.forensic_radar?.medium_count || 0} MEDIUM
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {flags.map((fl) => (
              <button
                key={fl.flag_id}
                onClick={() => onJumpToMetric(fl.metric_code)}
                className={`text-left p-3 rounded-lg border transition hover:border-[#6B1D57] flex flex-col justify-between gap-1.5 ${subBg}`}
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-xs font-bold leading-snug">{fl.title}</span>
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold shrink-0 ${
                      fl.severity === "HIGH"
                        ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                        : fl.severity === "MEDIUM"
                        ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                        : "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                    }`}
                  >
                    {fl.severity}
                  </span>
                </div>
                <div className="text-xs font-mono font-semibold text-[#6B1D57] dark:text-amber-300">{fl.headline}</div>
                <p className={`text-[11px] leading-relaxed ${muted}`}>{fl.detail}</p>
                <div className="flex items-center justify-between text-[10px] font-mono pt-1 opacity-80">
                  <span>{fl.citation}</span>
                  <span className="flex items-center gap-0.5 text-[#6B1D57] dark:text-amber-300 font-semibold">
                    Verify PDF <ExternalLink className="w-2.5 h-2.5" />
                  </span>
                </div>
              </button>
            ))}
            {flags.length === 0 && (
              <div className={`col-span-2 p-6 text-center text-xs ${muted}`}>
                No forensic anomalies detected for this deal.
              </div>
            )}
          </div>
        </div>

        <div className={`lg:col-span-5 rounded-xl border p-4 space-y-3 ${cardBg}`}>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <GitCompare className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" />
              <h2 className="text-sm font-bold">Filing Drift: DRHP → RHP</h2>
            </div>
            <span className={`text-[11px] font-mono ${muted}`}>{deltas.length} revision(s)</span>
          </div>

          {deltas.length > 0 ? (
            <div className="space-y-2.5">
              {deltas.map((d) => (
                <div key={`${d.field_name}-${d.period}`} className={`p-3 rounded-lg border space-y-1.5 ${subBg}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold">{d.label}</span>
                    {d.pct_change !== null ? (
                      <span
                        className={`inline-flex items-center gap-0.5 px-2 py-0.5 rounded text-[11px] font-mono font-bold ${
                          d.direction === "DOWN"
                            ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                            : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                        }`}
                      >
                        {d.direction === "DOWN" ? <ArrowDownRight className="w-3 h-3" /> : <ArrowUpRight className="w-3 h-3" />}
                        {d.pct_change > 0 ? "+" : ""}
                        {d.pct_change}%
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-slate-500/15">UPDATED</span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 text-xs font-mono">
                    <span className={`line-through ${muted}`}>{d.drhp_display}</span>
                    <span className={muted}>→</span>
                    <span className="font-bold">{d.rhp_display}</span>
                  </div>
                  <p className={`text-[11px] ${muted}`}>{d.commentary}</p>
                  <div className={`text-[10px] font-mono ${muted}`}>
                    {d.drhp_citation} → {d.rhp_citation}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className={`p-6 rounded-lg border border-dashed text-center text-xs ${muted} ${subBg}`}>
              Single statutory filing ingested. Upload both DRHP and RHP to activate automated cross-filing drift detection.
            </div>
          )}
        </div>
      </div>

      {/* Row 3: 3 Interactive Recharts Visualizations */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className={`lg:col-span-4 rounded-xl border p-4 space-y-2 ${cardBg}`}>
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5">
              <TrendingUp className="w-3.5 h-3.5 text-[#6B1D57] dark:text-amber-400" />
              Revenue, PAT &amp; OCF (₹ Cr)
            </h3>
            <span className={`text-[10px] font-mono ${muted}`}>FY24 – FY26</span>
          </div>
          <div className="h-60 w-full">
            {trajData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={trajData} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} />
                  <XAxis dataKey="period" tick={{ fill: axisColor, fontSize: 11 }} />
                  <YAxis tick={{ fill: axisColor, fontSize: 11 }} />
                  <Tooltip contentStyle={tooltipStyle} formatter={(v: any) => [`₹${Number(v).toFixed(2)} Cr`, ""]} />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <ReferenceLine y={0} stroke={axisColor} />
                  <Bar dataKey="revenue_cr" name="Revenue" fill="#6B1D57" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="pat_cr" name="Restated PAT" fill="#059669" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="ocf_cr" name="Operating CF" fill="#D97706" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className={`h-full flex items-center justify-center text-xs ${muted}`}>Financial trajectory unavailable</div>
            )}
          </div>
        </div>

        <div className={`lg:col-span-4 rounded-xl border p-4 space-y-2 ${cardBg}`}>
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider">Peer P/E Valuation (x)</h3>
            {peerBench?.peer_median_pe && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-300">
                Median {peerBench.peer_median_pe}x
              </span>
            )}
          </div>
          <div className="h-60 w-full">
            {peerChartData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={peerChartData} layout="vertical" margin={{ top: 6, right: 18, left: 10, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke={gridStroke} horizontal={false} />
                  <XAxis type="number" tick={{ fill: axisColor, fontSize: 11 }} unit="x" />
                  <YAxis type="category" dataKey="name" width={125} tick={{ fill: axisColor, fontSize: 10 }} />
                  <Tooltip contentStyle={tooltipStyle} formatter={(v: any) => [`${Number(v).toFixed(2)}x`, "P/E Multiple"]} />
                  <Bar dataKey="pe" radius={[0, 4, 4, 0]}>
                    {peerChartData.map((entry, idx) => (
                      <Cell key={idx} fill={entry.isIssuer ? "#D97706" : "#6B1D57"} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className={`h-full flex items-center justify-center text-xs ${muted}`}>No listed peer P/E data extracted</div>
            )}
          </div>
        </div>

        <div className={`lg:col-span-4 rounded-xl border p-4 flex flex-col justify-between space-y-2 ${cardBg}`}>
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5">
              <Layers className="w-3.5 h-3.5 text-[#6B1D57] dark:text-amber-400" />
              Anchor Book &amp; SEBI Nov 2025 Audit
            </h3>
            {anchorAudit?.available && (
              <span className="text-[10px] font-mono font-semibold">₹{anchorAudit.total_amount_cr} Cr</span>
            )}
          </div>

          {anchorAudit?.available && anchorMixData.length > 0 ? (
            <>
              <div className="h-36 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie data={anchorMixData} dataKey="value" nameKey="name" innerRadius={38} outerRadius={60} paddingAngle={2}>
                      {anchorMixData.map((e, i) => (
                        <Cell key={i} fill={e.color} />
                      ))}
                    </Pie>
                    <Tooltip contentStyle={tooltipStyle} formatter={(v: any, _n: any, item: any) => [`₹${v} Cr (${item.payload.pct}%)`, item.payload.name]} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-1.5 text-[11px]">
                <div className="flex flex-wrap gap-1.5 font-mono">
                  <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">
                    MF {anchorAudit.mix?.mf_pct}% (≥33.3% {anchorAudit.sebi_nov2025_checks?.mf_floor_33_33.status})
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">
                    Ins {anchorAudit.mix?.insurer_pct}% (≥6.67% {anchorAudit.sebi_nov2025_checks?.insurer_pension_floor_6_67.status})
                  </span>
                </div>
                {anchorAudit.lockin_overhang && (
                  <div className={`p-2 rounded border text-[10.5px] font-mono ${subBg}`}>
                    <div className="font-semibold">
                      Day-30 Unlock (50%): ₹{anchorAudit.lockin_overhang.day_30_tranche.total_cr} Cr
                      <span className="text-amber-600 dark:text-amber-300">
                        {" "}(FPI ₹{anchorAudit.lockin_overhang.day_30_tranche.fpi_cr} Cr)
                      </span>
                    </div>
                    <div className={`${muted} mt-0.5`}>
                      SEBI ₹5 Cr Ticket Audit: {anchorAudit.sebi_nov2025_checks?.min_ticket_5cr_audit.rows_below_5cr}/
                      {anchorAudit.investor_rows} scheme rows &lt;₹5 Cr
                    </div>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className={`flex-1 flex items-center justify-center text-xs ${muted}`}>
              Anchor Intimation Letter not yet uploaded for this deal.
            </div>
          )}
        </div>
      </div>

      {/* Row 4 (U-05): Interactive Price Band & Post-Listing Sensitivity Lab */}
      {simMetrics && (
        <div className={`rounded-xl border p-4 space-y-3 ${cardBg}`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Sliders className="w-4 h-4 text-[#6B1D57] dark:text-amber-400" />
              <div>
                <h3 className="text-sm font-bold">Interactive Price Band &amp; Post-Listing Sensitivity</h3>
                <p className={`text-[11px] ${muted}`}>
                  Drag to stress-test valuation multiples, Bank &lt;1% holding ceiling, and 5% Stop-Loss across Floor, Cap, and listing scenarios.
                </p>
              </div>
            </div>
            <div className="flex items-center gap-1.5 text-xs font-mono">
              {sens?.floor_price && (
                <button
                  onClick={() => setSimPrice(sens.floor_price!)}
                  className={`px-2.5 py-1 rounded border ${simPrice === sens.floor_price ? "bg-[#6B1D57] text-white border-[#6B1D57]" : subBg}`}
                >
                  Floor ₹{sens.floor_price}
                </button>
              )}
              <button
                onClick={() => setSimPrice(baseCap)}
                className={`px-2.5 py-1 rounded border ${simPrice === baseCap ? "bg-[#6B1D57] text-white border-[#6B1D57]" : subBg}`}
              >
                Cap ₹{baseCap}
              </button>
              <button
                onClick={() => setSimPrice(Math.round(baseCap * 1.15))}
                className={`px-2.5 py-1 rounded border ${simPrice === Math.round(baseCap * 1.15) ? "bg-[#6B1D57] text-white border-[#6B1D57]" : subBg}`}
              >
                +15% Listing
              </button>
              <button
                onClick={() => setSimPrice(Math.round(baseCap * 0.9))}
                className={`px-2.5 py-1 rounded border ${simPrice === Math.round(baseCap * 0.9) ? "bg-[#6B1D57] text-white border-[#6B1D57]" : subBg}`}
              >
                -10% Drawdown
              </button>
            </div>
          </div>

          <div className="flex items-center gap-4">
            <span className="text-xs font-mono font-semibold w-16">₹{sliderMin}</span>
            <input
              type="range"
              min={sliderMin}
              max={sliderMax}
              step={1}
              value={simPrice}
              onChange={(e) => setSimPrice(Number(e.target.value))}
              className="flex-1 accent-[#6B1D57] cursor-pointer"
            />
            <span className="text-xs font-mono font-semibold w-16 text-right">₹{sliderMax}</span>
            <div className="px-3 py-1 rounded-lg bg-[#6B1D57] text-white font-mono text-sm font-bold min-w-[115px] text-center">
              ₹{simPrice}{" "}
              <span className="text-[10px] font-normal opacity-90">
                ({simMetrics.vsCapPct >= 0 ? "+" : ""}
                {simMetrics.vsCapPct.toFixed(1)}%)
              </span>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 font-mono">
            {[
              { lbl: "Market Cap", val: `₹${simMetrics.mcapCr.toFixed(2)} Cr` },
              { lbl: "FY26 P/E", val: simMetrics.pe ? `${simMetrics.pe.toFixed(2)}x` : "NM" },
              { lbl: "FY26 P/B", val: simMetrics.pb ? `${simMetrics.pb.toFixed(2)}x` : "N/A" },
              { lbl: "EV / EBITDA", val: simMetrics.evEbitda ? `${simMetrics.evEbitda.toFixed(2)}x` : "N/A" },
              { lbl: "Bank <1% Ceiling", val: `₹${simMetrics.bank1PctCr.toFixed(2)} Cr` },
              { lbl: "5% Stop-Loss Trigger", val: `₹${simMetrics.stopLossPrice.toFixed(2)}` },
            ].map((item) => (
              <div key={item.lbl} className={`p-2.5 rounded-lg border ${subBg}`}>
                <div className={`text-[10px] font-sans uppercase tracking-wider ${muted}`}>{item.lbl}</div>
                <div className="text-sm font-bold mt-0.5">{item.val}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
