import React, { useEffect, useState } from "react";
import { AlertTriangle, Calculator, Sliders, TrendingUp } from "lucide-react";
import type { ActorRole, AuPolicySuite, AuTreasuryWorking } from "../api";
import { postJson } from "../api";

interface AuTreasuryPanelProps {
  dealId: string;
  actorId: string;
  role: ActorRole;
  isReadOnly: boolean;
  initialBidRoute?: string;
  initialStopLossWaiver?: boolean;
  capPrice?: number;
  treasury?: AuTreasuryWorking;
  policySuite?: AuPolicySuite;
  onSimulated: (msg: string) => Promise<void>;
  onError: (msg: string) => void;
}

export const AuTreasuryPanel: React.FC<AuTreasuryPanelProps> = ({
  dealId,
  actorId,
  role,
  isReadOnly,
  initialBidRoute,
  initialStopLossWaiver,
  capPrice = 700,
  treasury,
  policySuite,
  onSimulated,
  onError,
}) => {
  const [bidCr, setBidCr] = useState(treasury?.application_bid_cr || "595.00");
  const [oversubX, setOversubX] = useState(treasury?.expected_oversub_x || "25.00");
  const [trepsPct, setTrepsPct] = useState(treasury?.treps_rate_pct || "6.50");
  const [fdPct, setFdPct] = useState(treasury?.fd_7d_rate_pct || "5.50");
  const [gmpInr, setGmpInr] = useState(treasury?.gmp_inr || "");
  const [bidRoute, setBidRoute] = useState<"QIB_NON_ANCHOR" | "ANCHOR">(
    initialBidRoute === "ANCHOR" ? "ANCHOR" : "QIB_NON_ANCHOR"
  );
  const [slWaiver, setSlWaiver] = useState<boolean>(Boolean(initialStopLossWaiver));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!treasury) return;
    setBidCr(treasury.application_bid_cr);
    setOversubX(treasury.expected_oversub_x);
    setTrepsPct(treasury.treps_rate_pct);
    setFdPct(treasury.fd_7d_rate_pct);
    setGmpInr(treasury.gmp_inr || "");
    setBidRoute(initialBidRoute === "ANCHOR" ? "ANCHOR" : "QIB_NON_ANCHOR");
    setSlWaiver(Boolean(initialStopLossWaiver));
  }, [dealId, treasury, initialBidRoute, initialStopLossWaiver]);

  if (!treasury || !policySuite) return null;

  const enteredBidNum = parseFloat(bidCr) || 0;
  const maxQibCr =
    treasury.max_qib_shares > 0 && capPrice > 0
      ? (treasury.max_qib_shares * capPrice) / 1e7
      : 0;
  const exceedsExchangeCap = maxQibCr > 0 && enteredBidNum > maxQibCr;

  const g = policySuite.capital_gauges;
  const gauges = [
    {
      label: "Internal 15% Mainboard Subscription Cap",
      used: `₹${g.mb_15pct_used_cr.toLocaleString("en-IN")} / ₹${g.mb_15pct_cap_cr.toLocaleString("en-IN")} Cr`,
      sub: `Post-Bid Headroom: ₹${g.mb_15pct_headroom_cr.toFixed(2)} Cr`,
      pct: Math.min(100, Math.max(0, g.mb_15pct_util_pct)),
      breach: g.mb_15pct_headroom_cr < 0,
      tight: g.mb_15pct_util_pct >= 90,
    },
    {
      label: "Regulatory 20% Direct CME Cap",
      used: `₹${g.dir_20pct_used_cr.toLocaleString("en-IN")} / ₹${g.dir_20pct_cap_cr.toLocaleString("en-IN")} Cr`,
      sub: `Post-Bid Headroom: ₹${g.dir_20pct_headroom_cr.toFixed(2)} Cr`,
      pct: Math.min(100, Math.max(0, g.dir_20pct_util_pct)),
      breach: g.dir_20pct_headroom_cr < 0,
      tight: g.dir_20pct_util_pct >= 85,
    },
    {
      label: "Industry / Group Allotment Cap (≤ ₹50 Cr)",
      used: `₹${g.allot_50cr_used_cr.toFixed(2)} / ₹50.00 Cr (@${treasury.expected_oversub_x}x)`,
      sub: `Allotment Headroom: ₹${(50 - g.allot_50cr_used_cr).toFixed(2)} Cr`,
      pct: Math.min(100, Math.max(0, g.allot_50cr_util_pct)),
      breach: g.allot_50cr_used_cr > 50,
      tight: g.allot_50cr_util_pct >= 80,
    },
    {
      label: "Bank Post-Issue Equity Holding (< 1.00%)",
      used: `${g.bank_1pct_used_pct.toFixed(2)}% / 1.00%`,
      sub: `${treasury.expected_allotment_shares.toLocaleString("en-IN")} expected allotted shares`,
      pct: Math.min(100, Math.max(0, g.bank_1pct_used_pct * 100)),
      breach: g.bank_1pct_used_pct >= 1.0,
      tight: g.bank_1pct_used_pct >= 0.8,
    },
  ];

  const inputCls =
    "w-full px-2.5 py-1.5 rounded-lg bg-[#09090D] border border-white/15 focus:border-[#EC691F] text-xs font-mono text-white outline-none";

  return (
    <div className="au-card rounded-2xl p-5 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] pb-3">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-xl bg-[#EC691F]/15 border border-[#EC691F]/40 flex items-center justify-center">
            <Calculator className="w-4 h-4 text-[#EC691F]" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-white">
              AU Treasury Dual-Track Bid, TREPS/FD Funding &amp; Pro-Rata Matrix
            </h3>
            <p className="text-[11px] text-zinc-400">
              Application Bid: <strong className="text-white font-mono">₹{treasury.application_bid_cr} Cr</strong> (
              {treasury.snapped_shares.toLocaleString("en-IN")} sh = {treasury.snapped_lots.toLocaleString("en-IN")} lots of{" "}
              {treasury.lot_size}) → Expected Allotment:{" "}
              <strong className="text-emerald-400 font-mono">
                ₹{treasury.expected_allotment_cr} Cr @ {treasury.expected_oversub_x}x
              </strong>
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          <span className="px-2.5 py-1 rounded-lg bg-[#16161F] border border-white/10 text-zinc-300">
            CoF ({treasury.money_blocked_days}d): <strong className="text-[#FDBA8C]">₹{treasury.cost_of_funds_lakhs} L</strong>
          </span>
          <span className="px-2.5 py-1 rounded-lg bg-[#16161F] border border-white/10 text-zinc-300">
            5% SL: <strong className="text-amber-300">₹{treasury.stop_loss_trigger_price}</strong> · 80% MAT:{" "}
            <strong className="text-amber-300">₹{treasury.mat_80pct_trigger_price}</strong>
          </span>
        </div>
      </div>

      {/* Top Grid: Controls (5) + 4 Live Capital Gauges (7) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 p-4 rounded-xl bg-[#16161F] border border-white/[0.08] space-y-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-bold text-white">
              <Sliders className="w-3.5 h-3.5 text-[#EC691F]" /> Bid &amp; Funding Parameters
            </span>
            {maxQibCr > 0 && (
              <span className="text-[10px] font-mono text-zinc-400">
                NSE Max QIB: ₹{maxQibCr.toFixed(2)} Cr
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">Application Bid (₹ Cr)</label>
              <input disabled={isReadOnly} type="number" step="1" value={bidCr} onChange={(e) => setBidCr(e.target.value)} className={inputCls} />
            </div>
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">Expected QIB Oversub (x)</label>
              <input disabled={isReadOnly} type="number" step="5" value={oversubX} onChange={(e) => setOversubX(e.target.value)} className={inputCls} />
            </div>
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">TREPS Borrowing (%)</label>
              <input disabled={isReadOnly} type="number" step="0.1" value={trepsPct} onChange={(e) => setTrepsPct(e.target.value)} className={inputCls} />
            </div>
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">7-Day FD Rate (%)</label>
              <input disabled={isReadOnly} type="number" step="0.1" value={fdPct} onChange={(e) => setFdPct(e.target.value)} className={inputCls} />
            </div>
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">Indicative GMP (₹/sh)*</label>
              <input disabled={isReadOnly} type="number" step="5" value={gmpInr} onChange={(e) => setGmpInr(e.target.value)} placeholder="Optional" className={inputCls} />
            </div>
            <div>
              <label className="block text-[10px] text-zinc-400 mb-1">Bidding Route</label>
              <select disabled={isReadOnly} value={bidRoute} onChange={(e) => setBidRoute(e.target.value as "QIB_NON_ANCHOR" | "ANCHOR")} className={inputCls}>
                <option value="QIB_NON_ANCHOR" className="bg-[#111117]">QIB Non-Anchor</option>
                <option value="ANCHOR" className="bg-[#111117]">Anchor (30d/90d)</option>
              </select>
            </div>
          </div>

          {exceedsExchangeCap && (
            <div className="p-2.5 rounded-lg bg-amber-500/15 border border-amber-500/40 text-[11px] text-amber-200 flex items-start gap-2">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
              <span>
                Entered bid exceeds NSE Post-Anchor Max QIB ceiling (₹{maxQibCr.toFixed(2)} Cr /{" "}
                {treasury.max_qib_shares.toLocaleString("en-IN")} sh). Engine auto-caps &amp; snaps to exact multiples of{" "}
                {treasury.lot_size} shares.
              </span>
            </div>
          )}

          <label className="flex items-center gap-2 text-[11px] text-zinc-300">
            <input disabled={isReadOnly} type="checkbox" checked={slWaiver} onChange={(e) => setSlWaiver(e.target.checked)} />
            IC Stop-Loss Waiver logged (required for Anchor route)
          </label>

          <div className="flex flex-wrap gap-2">
            <button
              disabled={isReadOnly || busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const res = await postJson(
                    `/api/v1/deals/${dealId}/simulate-bid`,
                    {
                      proposed_bid_cr: parseFloat(bidCr) || 595,
                      bid_route: bidRoute,
                      stop_loss_waiver: slWaiver,
                      expected_qib_oversub_x: parseFloat(oversubX) || 25,
                      treps_rate_pct: parseFloat(trepsPct) || 6.5,
                      fd_7d_rate_pct: parseFloat(fdPct) || 5.5,
                      gmp_inr: gmpInr.trim() ? parseFloat(gmpInr) : null,
                    },
                    actorId,
                    role
                  );
                  await onSimulated(`Simulated ₹${bidCr} Cr @ ${oversubX}x → Policy: ${res.overall_policy}`);
                } catch (e: any) {
                  onError(e.message || "Bid simulation failed");
                } finally {
                  setBusy(false);
                }
              }}
              className="flex-1 py-2 px-3 rounded-xl bg-[#EC691F] hover:bg-[#F97B35] disabled:opacity-40 text-white text-xs font-bold transition-colors"
            >
              {busy ? "Recalculating Limits..." : "Run Dual-Track Simulation"}
            </button>
            <button
              disabled={isReadOnly || busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const snap = await postJson(
                    `/api/v1/desk/exposures/commit`,
                    {
                      deal_id: dealId,
                      profile: policySuite.profile,
                      committed_bid_cr: parseFloat(treasury.application_bid_cr) || parseFloat(bidCr) || 0,
                      expected_allotment_cr: parseFloat(treasury.expected_allotment_cr) || 0,
                      status: "ACTIVE",
                    },
                    actorId,
                    role
                  );
                  await onSimulated(
                    `Committed ₹${treasury.application_bid_cr} Cr to Bank Desk · Remaining 15% MB Headroom: ₹${snap.available_headroom_cr?.mainboard_15} Cr`
                  );
                } catch (e: any) {
                  onError(e.message || "Failed to commit bid to Bank Desk");
                } finally {
                  setBusy(false);
                }
              }}
              className="py-2 px-3 rounded-xl bg-[#1E192E] hover:bg-[#2A2242] border border-[#A78BFA]/35 disabled:opacity-40 text-zinc-100 text-xs font-semibold transition-colors"
            >
              Commit Bid to Bank Desk
            </button>
          </div>
          {policySuite.desk_snapshot && !isReadOnly && (
            <div className="p-2.5 rounded-lg bg-[#09090D] border border-white/[0.08] text-[10.5px] font-mono text-zinc-300 space-y-1">
              <div className="flex items-center justify-between text-zinc-400">
                <span>ACTIVE DESK PIPELINE ({policySuite.desk_snapshot.exposures.length} entries)</span>
                <span className="text-emerald-300">
                  15% MB Avail: ₹{policySuite.desk_snapshot.available_headroom_cr.mainboard_15} Cr
                </span>
              </div>
              <div className="truncate text-zinc-400">
                {policySuite.desk_snapshot.exposures
                  .filter((e) => e.category !== "EXISTING_EQUITY")
                  .map((e) => `${e.issuer_name.split(" ")[0]} ₹${e.committed_bid_cr}Cr`)
                  .join(" · ")}
              </div>
            </div>
          )}
        </div>

        {/* 4 Live Capacity Gauges */}
        <div className="lg:col-span-7 grid grid-cols-1 sm:grid-cols-2 gap-3">
          {gauges.map((item) => (
            <div key={item.label} className="p-3.5 rounded-xl bg-[#16161F] border border-white/[0.08] flex flex-col justify-between gap-2">
              <div className="flex items-start justify-between gap-2">
                <span className="text-[11px] font-semibold text-zinc-200 leading-snug">{item.label}</span>
                <span
                  className={`px-1.5 py-0.5 rounded font-mono text-[10px] font-bold shrink-0 ${
                    item.breach
                      ? "bg-rose-500/20 text-rose-300"
                      : item.tight
                      ? "bg-amber-500/20 text-amber-300"
                      : "bg-emerald-500/20 text-emerald-300"
                  }`}
                >
                  {isReadOnly ? "MASKED" : `${item.pct.toFixed(1)}%`}
                </span>
              </div>
              <div className="text-xs font-mono font-bold text-white">
                {isReadOnly ? "[REDACTED — AUDITOR_READONLY]" : item.used}
              </div>
              <div className="w-full h-2 rounded-full bg-[#09090D] overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    item.breach ? "bg-rose-500" : item.tight ? "bg-amber-400" : "bg-emerald-400"
                  }`}
                  style={{ width: isReadOnly ? "0%" : `${item.pct}%` }}
                />
              </div>
              <div className="text-[10.5px] font-mono text-zinc-400">
                {isReadOnly ? "Internal headroom masked" : item.sub}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Pro-Rata Allotment & Annualized Return Matrix (25x to 200x) */}
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-1.5">
            <TrendingUp className="w-3.5 h-3.5 text-[#EC691F]" /> Pro-Rata Allotment &amp; Annualized Return Matrix (25x – 200x)
          </div>
          {treasury.gmp_caveat && (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/35 text-[10.5px] font-mono text-amber-300">
              <AlertTriangle className="w-3 h-3" /> GMP ₹{treasury.gmp_inr} (+{treasury.gmp_premium_pct}%) · {treasury.gmp_caveat}
            </span>
          )}
        </div>

        <div className="overflow-x-auto rounded-xl border border-white/[0.08]">
          <table className="w-full text-xs font-mono">
            <thead className="bg-[#16161F] text-zinc-400 text-[11px]">
              <tr>
                <th className="text-left px-3.5 py-2">QIB Subscription</th>
                <th className="text-right px-3.5 py-2">Pro-Rata Shares</th>
                <th className="text-right px-3.5 py-2">Allotment (₹ Cr)</th>
                <th className="text-right px-3.5 py-2">Cost of Funds (₹ Cr)</th>
                <th className="text-right px-3.5 py-2">Gross Gain* (₹ Cr)</th>
                <th className="text-right px-3.5 py-2">Net Return* (₹ Cr)</th>
                <th className="text-right px-3.5 py-2">Annld. Return* (%)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06]">
              {treasury.pro_rata_matrix.map((row) => (
                <tr key={row.oversub_x} className="hover:bg-[#181822]/80">
                  <td className="px-3.5 py-2 font-bold text-[#FDBA8C]">{row.oversub_x}x</td>
                  <td className="px-3.5 py-2 text-right text-zinc-200">{row.allot_shares.toLocaleString("en-IN")}</td>
                  <td className="px-3.5 py-2 text-right font-bold text-white">₹{row.allot_cr.toFixed(2)}</td>
                  <td className="px-3.5 py-2 text-right text-zinc-400">₹{row.cost_of_funds_cr.toFixed(4)}</td>
                  <td className="px-3.5 py-2 text-right text-zinc-200">
                    {row.gross_gain_cr !== null ? `₹${row.gross_gain_cr.toFixed(2)}` : "—"}
                  </td>
                  <td className="px-3.5 py-2 text-right font-bold text-emerald-400">
                    {row.net_gain_cr !== null ? `₹${row.net_gain_cr.toFixed(2)}` : "—"}
                  </td>
                  <td className="px-3.5 py-2 text-right font-bold text-[#EC691F]">
                    {row.annualized_return_pct !== null ? `${row.annualized_return_pct.toFixed(1)}%` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
