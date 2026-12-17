import React from "react";
import { AuTreasuryWorking } from "../api";

interface Props {
  treasury?: AuTreasuryWorking | null;
}

export const AuTreasuryPanel: React.FC<Props> = ({ treasury }) => {
  if (!treasury) return null;

  return (
    <div className="au-card rounded-2xl p-5 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="text-[10px] uppercase tracking-[0.14em] text-[#EC691F] font-semibold">
            AU Treasury Dual-Track Engine
          </span>
          <h3 className="text-base font-bold text-[#F3F0FA] mt-0.5">
            Application Bid, TREPS/FD Funding Cost &amp; Pro-Rata Return Matrix
          </h3>
        </div>
        <div className="flex items-center gap-2 text-xs font-mono tabular-nums">
          <span
            className={`px-2.5 py-1 rounded-full border ${
              treasury.within_max_qib_cap
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                : "border-rose-500/30 bg-rose-500/10 text-rose-300"
            }`}
          >
            {treasury.snapped_lots.toLocaleString()} lots · {treasury.snapped_shares.toLocaleString()} sh (Lot {treasury.lot_size})
          </span>
          <span className="px-2.5 py-1 rounded-full border border-white/10 bg-[#181822] text-[#9D94B8]">
            {treasury.money_blocked_days}d ASBA Block
          </span>
        </div>
      </div>

      {/* Key Funding KPI Strip */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <div className="rounded-xl bg-[#181822] border border-white/5 p-3">
          <div className="text-[10px] uppercase tracking-wider text-[#9D94B8]">Application Bid</div>
          <div className="text-lg font-bold font-mono tabular-nums text-[#F3F0FA] mt-1">
            ₹{Number(treasury.application_bid_cr).toFixed(2)} Cr
          </div>
          <div className="text-[11px] font-mono text-[#9D94B8] mt-0.5">
            Max QIB: {treasury.max_qib_shares.toLocaleString()} sh
          </div>
        </div>

        <div className="rounded-xl bg-[#181822] border border-white/5 p-3">
          <div className="text-[10px] uppercase tracking-wider text-[#9D94B8]">FD / CA Split</div>
          <div className="text-sm font-bold font-mono tabular-nums text-[#F3F0FA] mt-1">
            ₹{Number(treasury.fd_placement_cr).toFixed(2)} / ₹{Number(treasury.current_account_cr).toFixed(2)} Cr
          </div>
          <div className="text-[11px] font-mono text-[#9D94B8] mt-0.5">
            TREPS {treasury.treps_rate_pct}% vs FD {treasury.fd_7d_rate_pct}%
          </div>
        </div>

        <div className="rounded-xl bg-[#181822] border border-white/5 p-3">
          <div className="text-[10px] uppercase tracking-wider text-[#9D94B8]">3d Cost of Funds</div>
          <div className="text-lg font-bold font-mono tabular-nums text-[#FBBF24] mt-1">
            ₹{Number(treasury.cost_of_funds_lakhs).toFixed(2)} L
          </div>
          <div className="text-[11px] font-mono text-[#9D94B8] mt-0.5">
            Spread: {treasury.funding_spread_pct}% p.a.
          </div>
        </div>

        <div className="rounded-xl bg-[#181822] border border-white/5 p-3">
          <div className="text-[10px] uppercase tracking-wider text-[#9D94B8]">
            Exp. Allot ({treasury.expected_oversub_x}x)
          </div>
          <div className="text-lg font-bold font-mono tabular-nums text-[#34D399] mt-1">
            ₹{Number(treasury.expected_allotment_cr).toFixed(2)} Cr
          </div>
          <div className="text-[11px] font-mono text-[#9D94B8] mt-0.5">
            {treasury.expected_allotment_shares.toLocaleString()} sh (50x: ₹{Number(treasury.expected_allotment_50x_cr).toFixed(2)} Cr)
          </div>
        </div>

        <div className="rounded-xl bg-[#181822] border border-white/5 p-3">
          <div className="text-[10px] uppercase tracking-wider text-[#9D94B8]">Stop-Loss / 80% MAT</div>
          <div className="text-lg font-bold font-mono tabular-nums text-[#FB7185] mt-1">
            ₹{Number(treasury.stop_loss_trigger_price).toFixed(2)}
          </div>
          <div className="text-[11px] font-mono text-[#9D94B8] mt-0.5">
            80% MAT: ₹{Number(treasury.mat_80pct_trigger_price).toFixed(2)}
          </div>
        </div>
      </div>

      {/* GMP Caveat Banner if present */}
      {treasury.gmp_inr && (
        <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 font-semibold">
              UNOFFICIAL GMP
            </span>
            <span className="font-mono font-semibold text-[#F3F0FA]">
              ₹{treasury.gmp_inr} (+{treasury.gmp_premium_pct}%)
            </span>
            <span className="text-[#9D94B8]">
              {treasury.gmp_source} · {treasury.gmp_timestamp}
            </span>
          </div>
          <span className="text-[11px] text-amber-200/80">{treasury.gmp_caveat}</span>
        </div>
      )}

      {/* 25x-200x Pro-Rata Return Matrix */}
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="w-full text-xs">
          <thead className="bg-[#181822] text-[#9D94B8] uppercase text-[10px] tracking-wider">
            <tr>
              <th className="px-3 py-2 text-left">QIB Oversub</th>
              <th className="px-3 py-2 text-right">Allot Shares</th>
              <th className="px-3 py-2 text-right">Allot Value (₹ Cr)</th>
              <th className="px-3 py-2 text-right">Funding Cost (₹ Cr)</th>
              <th className="px-3 py-2 text-right">Gross Gain (₹ Cr)</th>
              <th className="px-3 py-2 text-right">Net Gain (₹ Cr)</th>
              <th className="px-3 py-2 text-right">Ann. Return %</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5 font-mono tabular-nums">
            {treasury.pro_rata_matrix.map((row) => (
              <tr key={row.oversub_x} className="hover:bg-white/[0.02]">
                <td className="px-3 py-2 font-semibold text-[#F3F0FA]">{row.oversub_x}x</td>
                <td className="px-3 py-2 text-right text-[#D7D2E5]">{row.allot_shares.toLocaleString()}</td>
                <td className="px-3 py-2 text-right text-[#D7D2E5]">₹{row.allot_cr.toFixed(2)}</td>
                <td className="px-3 py-2 text-right text-[#FBBF24]">₹{row.cost_of_funds_cr.toFixed(4)}</td>
                <td className="px-3 py-2 text-right text-[#D7D2E5]">
                  {row.gross_gain_cr !== null ? `₹${row.gross_gain_cr.toFixed(2)}` : "N/A"}
                </td>
                <td
                  className={`px-3 py-2 text-right font-semibold ${
                    row.net_gain_cr === null
                      ? "text-[#9D94B8]"
                      : row.net_gain_cr >= 0
                      ? "text-[#34D399]"
                      : "text-[#FB7185]"
                  }`}
                >
                  {row.net_gain_cr !== null ? `₹${row.net_gain_cr.toFixed(2)}` : "N/A"}
                </td>
                <td className="px-3 py-2 text-right font-semibold text-[#EC691F]">
                  {row.annualized_return_pct !== null ? `${row.annualized_return_pct.toFixed(2)}%` : "N/A"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
