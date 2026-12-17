import React from "react";
import { AuPolicySuite } from "../api";

interface Props {
  suite?: AuPolicySuite | null;
}

const statusPill = (status: string) => {
  if (status === "PASS") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (status === "FAIL" || status === "BLOCKED") return "border-rose-500/30 bg-rose-500/10 text-rose-300";
  return "border-amber-500/30 bg-amber-500/10 text-amber-300";
};

export const AuPolicyMatrixPanel: React.FC<Props> = ({ suite }) => {
  if (!suite) return null;
  const g = suite.capital_gauges;

  return (
    <div className="au-card rounded-2xl p-5 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="text-[10px] uppercase tracking-[0.14em] text-[#7C4DFF] font-semibold">
            AU Bank Policy-as-Code ({suite.profile})
          </span>
          <h3 className="text-base font-bold text-[#F3F0FA] mt-0.5">
            {suite.rules.length}-Rule Mandatory, Qualitative &amp; Capital Exposure Matrix
          </h3>
        </div>
        <div className="flex items-center gap-2 text-xs font-mono">
          <span className={`px-3 py-1 rounded-full border font-semibold ${statusPill(suite.overall_status)}`}>
            {suite.overall_status} ({suite.pass_count}/{suite.rules.length} PASS)
          </span>
        </div>
      </div>

      {/* Capital Exposure Progress Gauges */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
        {[
          {
            label: "15% Cap Funds (MB+IPO)",
            used: `₹${g.mb_15pct_used_cr.toFixed(1)} Cr`,
            cap: `₹${g.mb_15pct_cap_cr.toFixed(1)} Cr`,
            pct: g.mb_15pct_util_pct,
          },
          {
            label: "20% Net Worth (Direct Eq)",
            used: `₹${g.dir_20pct_used_cr.toFixed(1)} Cr`,
            cap: `₹${g.dir_20pct_cap_cr.toFixed(1)} Cr`,
            pct: g.dir_20pct_util_pct,
          },
          {
            label: "₹50 Cr Max Allotment",
            used: `₹${g.allot_50cr_used_cr.toFixed(2)} Cr`,
            cap: "₹50.00 Cr",
            pct: g.allot_50cr_util_pct,
          },
          {
            label: "1% Bank Holding Cap",
            used: `${g.bank_1pct_used_pct.toFixed(3)}%`,
            cap: "1.000%",
            pct: Math.min(100, g.bank_1pct_used_pct * 100),
          },
        ].map((item) => (
          <div key={item.label} className="rounded-xl bg-[#181822] border border-white/5 p-3">
            <div className="flex items-center justify-between text-[11px]">
              <span className="text-[#9D94B8]">{item.label}</span>
              <span className="font-mono text-[#F3F0FA] font-semibold">{item.pct.toFixed(1)}%</span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-white/10 mt-2 overflow-hidden">
              <div
                className={`h-full rounded-full ${
                  item.pct >= 100 ? "bg-rose-500" : item.pct >= 80 ? "bg-amber-400" : "bg-[#EC691F]"
                }`}
                style={{ width: `${Math.min(100, Math.max(2, item.pct))}%` }}
              />
            </div>
            <div className="flex items-center justify-between text-[10px] font-mono text-[#9D94B8] mt-1.5">
              <span>Used: {item.used}</span>
              <span>Cap: {item.cap}</span>
            </div>
          </div>
        ))}
      </div>

      {/* Full Policy Rules Table */}
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="w-full text-xs">
          <thead className="bg-[#181822] text-[#9D94B8] uppercase text-[10px] tracking-wider">
            <tr>
              <th className="px-3 py-2 text-left">Rule</th>
              <th className="px-3 py-2 text-left">Group</th>
              <th className="px-3 py-2 text-left">Criterion &amp; Clause</th>
              <th className="px-3 py-2 text-right">Threshold</th>
              <th className="px-3 py-2 text-right">Actual</th>
              <th className="px-3 py-2 text-right">Headroom</th>
              <th className="px-3 py-2 text-center">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5">
            {suite.rules.map((r) => (
              <tr key={r.rule_id} className="hover:bg-white/[0.02]">
                <td className="px-3 py-2 font-mono font-semibold text-[#F3F0FA] whitespace-nowrap">
                  {r.rule_id}
                </td>
                <td className="px-3 py-2 text-[10px] font-mono text-[#9D94B8] whitespace-nowrap">
                  {r.group}
                </td>
                <td className="px-3 py-2">
                  <div className="font-medium text-[#F3F0FA]">{r.rule_name}</div>
                  <div className="text-[11px] text-[#9D94B8]">{r.policy_clause}</div>
                </td>
                <td className="px-3 py-2 text-right font-mono tabular-nums text-[#D7D2E5] whitespace-nowrap">
                  {r.threshold_expr}
                </td>
                <td className="px-3 py-2 text-right font-mono tabular-nums text-[#F3F0FA] whitespace-nowrap">
                  {r.actual_value}
                </td>
                <td className="px-3 py-2 text-right font-mono tabular-nums text-[#9D94B8] whitespace-nowrap">
                  {r.headroom_value}
                </td>
                <td className="px-3 py-2 text-center whitespace-nowrap">
                  <span className={`px-2 py-0.5 rounded-full border text-[10px] font-mono font-semibold ${statusPill(r.status)}`}>
                    {r.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
