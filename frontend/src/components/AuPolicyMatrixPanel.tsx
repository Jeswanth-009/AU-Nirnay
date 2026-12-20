import React, { useState } from "react";
import { Building2, Scale, ShieldAlert, ShieldCheck } from "lucide-react";
import type { ActorRole, AuPolicySuite } from "../api";
import { postJson } from "../api";

interface AuPolicyMatrixPanelProps {
  dealId: string;
  actorId: string;
  role: ActorRole;
  isReadOnly: boolean;
  bidCr?: string;
  bidRoute?: string;
  suite?: AuPolicySuite;
  onBankModeChanged: (label: string) => Promise<void>;
  onError: (msg: string) => void;
}

const GROUP_META: Record<string, { title: string; badge: string }> = {
  MANDATORY: { title: "Mandatory AU Bank IPO Eligibility Checks", badge: "Sec vi / vii" },
  QUALITATIVE: { title: "Qualitative, Legal & Governance Conditions", badge: "Policy p.40" },
  EXPOSURE_LIMIT: { title: "Regulatory (RBI 2025 CME / Sec 19(2)) & Internal Capital Limits", badge: "Dual-Track" },
};

export const AuPolicyMatrixPanel: React.FC<AuPolicyMatrixPanelProps> = ({
  dealId,
  actorId,
  role,
  isReadOnly,
  bidCr,
  bidRoute,
  suite,
  onBankModeChanged,
  onError,
}) => {
  const [switching, setSwitching] = useState(false);

  if (!suite) return null;

  const groups = (["MANDATORY", "QUALITATIVE", "EXPOSURE_LIMIT"] as const)
    .map((key) => ({
      key,
      meta: GROUP_META[key],
      rows: suite.rules.filter((r) => r.group === key),
    }))
    .filter((g) => g.rows.length > 0);

  const statusTone =
    suite.overall_status === "PASS"
      ? "bg-emerald-500/20 border-emerald-500/40 text-emerald-300"
      : suite.overall_status === "FAIL"
      ? "bg-rose-500/20 border-rose-500/40 text-rose-300"
      : "bg-amber-500/20 border-amber-500/40 text-amber-300";

  return (
    <div className="space-y-4">
      {/* Unified Policy Header + AU SFB / Universal Bank Transition Toggle */}
      <div className="au-card rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          {suite.overall_status === "PASS" ? (
            <ShieldCheck className="w-5 h-5 text-emerald-400" />
          ) : (
            <ShieldAlert className="w-5 h-5 text-amber-400" />
          )}
          <div>
            <div className="text-sm font-bold text-white flex flex-wrap items-center gap-2">
              <span>AU Bank Policy-as-Code &amp; RBI 2025 CME Matrix</span>
              <span className="px-2 py-0.5 rounded bg-[#42265E] text-[10px] font-mono text-white">
                {suite.profile}
              </span>
              <span className={`px-2 py-0.5 rounded border text-[10px] font-mono font-bold ${statusTone}`}>
                DEAL APPROVAL: {suite.overall_status}
              </span>
              {suite.policy_verified_by_human ? (
                <span className="px-2 py-0.5 rounded border border-emerald-500/40 bg-emerald-500/15 text-emerald-300 text-[10px] font-mono font-bold" title="Policy version mapping reviewed by Checker — separate from deal-level approval">
                  Policy version checked
                  {suite.desk_snapshot?.policy_governance?.policy_verified_by
                    ? ` (${suite.desk_snapshot.policy_governance.policy_verified_by})`
                    : ""}
                </span>
              ) : (
                <>
                  <span className="px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/15 text-amber-300 text-[10px] font-mono font-bold">
                    PROVISIONAL CONFIG
                  </span>
                  {role === "CHECKER" && !isReadOnly && (
                    <button
                      disabled={switching}
                      onClick={async () => {
                        setSwitching(true);
                        try {
                          await postJson(
                            "/api/v1/desk/policy/verify",
                            {
                              policy_version: suite.policy_version || "AU_INVESTMENT_POLICY_2026_REV1",
                              policy_source_ref: "Board Approved AU Investment Policy (Checker Verified)",
                            },
                            actorId,
                            role
                          );
                          await onBankModeChanged("Policy Verified");
                        } catch (e: any) {
                          onError(e.message || "Policy verification failed");
                        } finally {
                          setSwitching(false);
                        }
                      }}
                      className="px-2.5 py-0.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[10px] font-mono font-bold transition-colors disabled:opacity-50"
                    >
                      Verify Policy Mapping
                    </button>
                  )}
                </>
              )}
            </div>
            <div className="text-[11px] font-mono text-zinc-400 mt-0.5">
              {suite.policy_version} · Active Bid: ₹{bidCr || "595.00"} Cr ({bidRoute || "QIB_NON_ANCHOR"}) · {suite.rules.length} Rules Evaluated
            </div>
            {suite.overall_status !== "PASS" && (() => {
              const blockers = suite.rules.filter((r) => ["FAIL", "BLOCKED", "MISSING_INPUT"].includes(r.status)).slice(0, 4);
              if (blockers.length === 0) return null;
              return (
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="font-semibold text-amber-300">Top blockers:</span>
                  {blockers.map((b) => (
                    <span key={b.rule_id} className="px-2 py-0.5 rounded bg-rose-500/15 border border-rose-500/30 text-rose-200 font-mono text-[10px] whitespace-nowrap">
                      {b.rule_id}: {b.rule_name} ({b.status})
                    </span>
                  ))}
                </div>
              );
            })()}
          </div>
        </div>

        <div className="flex items-center gap-1.5 text-[11px] font-mono">
          {(
            [
              { id: "AU_SFB", label: "AU SFB" },
              { id: "AU_UNIVERSAL_TRANSITION", label: "Universal Bank Transition" },
            ] as const
          ).map((bm) => {
            const activeBm = (suite.bank_mode || "AU_SFB") === bm.id;
            return (
              <button
                key={bm.id}
                disabled={isReadOnly || switching}
                onClick={async () => {
                  if (activeBm) return;
                  setSwitching(true);
                  try {
                    await postJson(`/api/v1/deals/${dealId}/bank-mode`, { bank_mode: bm.id }, actorId, role);
                    await onBankModeChanged(bm.label);
                  } catch (e: any) {
                    onError(e.message || "Failed to switch bank mode");
                  } finally {
                    setSwitching(false);
                  }
                }}
                className={`px-3 py-1.5 rounded-xl border transition-colors disabled:opacity-50 ${
                  activeBm
                    ? "bg-[#EC691F] border-[#EC691F] text-white font-bold shadow-[0_4px_16px_rgba(236,105,31,0.3)]"
                    : "bg-[#16161F] border-white/10 text-zinc-300 hover:border-[#EC691F]/45"
                }`}
              >
                {bm.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Governance & Approval Routing Card */}
      <div className="au-card rounded-2xl p-4 grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
        <div className="p-3 rounded-xl bg-[#16161F] border border-white/[0.08] space-y-1">
          <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400 flex items-center gap-1.5">
            <Building2 className="w-3.5 h-3.5 text-[#EC691F]" /> Recommending Committee
          </div>
          <div className="text-zinc-200 leading-relaxed">
            {(suite.profile === "SME" ? suite.governance.sme_committee : suite.governance.mainboard_committee).join(" · ")}
          </div>
        </div>
        <div className="p-3 rounded-xl bg-[#16161F] border border-white/[0.08] space-y-1">
          <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400 flex items-center gap-1.5">
            <Scale className="w-3.5 h-3.5 text-emerald-400" /> Final Approving Authority
          </div>
          <div className="font-semibold text-white">{suite.governance.final_approving_authority}</div>
          <div className="text-[11px] text-zinc-400">Deviations: {suite.governance.deviation_authority}</div>
        </div>
        <div className="p-3 rounded-xl bg-[#16161F] border border-white/[0.08] space-y-1">
          <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400 flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 text-[#A78BFA]" /> Surveillance &amp; MTM Policy
          </div>
          <div className="text-zinc-200">{suite.governance.post_investment_surveillance}</div>
          <div className="text-[11px] text-zinc-400">{suite.governance.mtm_valuation_policy}</div>
        </div>
      </div>

      {/* Grouped Policy Tables */}
      {groups.map((grp) => (
        <div key={grp.key} className="au-card rounded-2xl overflow-hidden">
          <div className="px-5 py-2.5 border-b border-white/[0.08] bg-[#14141D] flex items-center justify-between">
            <span className="text-xs font-bold text-white">{grp.meta.title}</span>
            <span className="px-2 py-0.5 rounded bg-[#42265E] text-[10px] font-mono text-white">
              {grp.rows.length} Rules · {grp.key === "QUALITATIVE" && suite.profile === "SME" ? "Policy p.42" : grp.meta.badge}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="font-mono text-[11px] bg-[#16161F] text-zinc-400">
                <tr>
                  <th className="text-left px-4 py-2">ID</th>
                  <th className="text-left px-4 py-2">Rule &amp; Clause</th>
                  <th className="text-left px-4 py-2">Threshold</th>
                  <th className="text-right px-4 py-2">Actual</th>
                  <th className="text-right px-4 py-2">Headroom</th>
                  <th className="text-right px-4 py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06] font-mono">
                {grp.rows.map((r) => (
                  <tr key={r.rule_id} className="hover:bg-[#181822]/70">
                    <td className="px-4 py-2.5 font-bold text-[#FDBA8C] whitespace-nowrap">{r.rule_id}</td>
                    <td className="px-4 py-2.5 font-sans">
                      <div className="font-semibold text-white">{r.rule_name}</div>
                      <div className="text-[10.5px] font-mono text-zinc-500">
                        {r.policy_clause}
                        {r.note ? ` · ${r.note}` : ""}
                      </div>
                    </td>
                    <td className="px-4 py-2.5 text-zinc-300">{r.threshold_expr}</td>
                    <td className={`px-4 py-2.5 text-right ${r.actual_value.includes("REDACTED") ? "text-[#FDBA8C] italic" : "text-white"}`}>
                      {r.actual_value}
                    </td>
                    <td className="px-4 py-2.5 text-right text-zinc-300">{r.headroom_value}</td>
                    <td className="px-4 py-2.5 text-right">
                      <span
                        className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${
                          r.status.startsWith("PASS")
                            ? "bg-emerald-500/20 text-emerald-300"
                            : r.status === "FAIL"
                            ? "bg-rose-500/20 text-rose-300"
                            : r.status === "NOT_APPLICABLE"
                            ? "bg-zinc-700/60 text-zinc-300"
                            : "bg-amber-500/20 text-amber-300"
                        }`}
                      >
                        {r.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
};
