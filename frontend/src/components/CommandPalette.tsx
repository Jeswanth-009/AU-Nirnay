import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  BookOpen,
  Database,
  FileSpreadsheet,
  LayoutDashboard,
  ScanLine,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import type { DealSummary } from "../api";

interface CommandPaletteProps {
  open: boolean;
  summary: DealSummary;
  onClose: () => void;
  onJumpMetric: (metricCode: string) => void;
  onOpenScreen: (screen: 0 | 1 | 2 | 3 | 4 | 5) => void;
  onOpenCopilot: () => void;
}

interface PaletteItem {
  id: string;
  group: string;
  title: string;
  subtitle: string;
  badge?: string;
  icon: React.ReactNode;
  run: () => void;
}

export const CommandPalette: React.FC<CommandPaletteProps> = ({
  open,
  summary,
  onClose,
  onJumpMetric,
  onOpenScreen,
  onOpenCopilot,
}) => {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);

  useEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const out: PaletteItem[] = [
      {
        id: "act-copilot",
        group: "Actions",
        title: "Ask the RHP — Citation Copilot",
        subtitle: "Query prospectus with Claim Verifier & clickable PDF jumps",
        badge: "AI Guarded",
        icon: <Sparkles className="w-4 h-4 text-[#EC691F]" />,
        run: () => {
          onClose();
          onOpenCopilot();
        },
      },
      {
        id: "nav-0",
        group: "Navigation",
        title: "Executive Deal Tear Sheet",
        subtitle: "KPI strip, Forensic Radar, DRHP→RHP Drift & Recharts",
        icon: <LayoutDashboard className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(0);
          onClose();
        },
      },
      {
        id: "nav-1",
        group: "Navigation",
        title: "Financials & PDF Bounding-Box Lineage",
        subtitle: "Verify every number on its highlighted RHP source page",
        icon: <FileSpreadsheet className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(1);
          onClose();
        },
      },
      {
        id: "nav-2",
        group: "Navigation",
        title: "Data Room & Live Bid / CME Simulator",
        subtitle: "Upload filings, compile pipeline, simulate bid ceilings",
        icon: <Database className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(2);
          onClose();
        },
      },
      {
        id: "nav-3",
        group: "Navigation",
        title: "OCR & Dual-Parser Verification Studio",
        subtitle: "Confirm or override cropped scanned PDF clauses",
        icon: <ScanLine className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(3);
          onClose();
        },
      },
      {
        id: "nav-4",
        group: "Navigation",
        title: "Policy-as-Code, Version Diff & 4-Eyes Vault",
        subtitle: "RBI 2025 CME, 4-Eyes Checker lock & SHA-256 chain",
        icon: <ShieldCheck className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(4);
          onClose();
        },
      },
      {
        id: "nav-5",
        group: "Navigation",
        title: "10-Section IC Note Reader",
        subtitle: "Review EXT/CALC/SYNTH tags and blank Section 10 gate",
        icon: <BookOpen className="w-4 h-4 text-[#A78BFA]" />,
        run: () => {
          onOpenScreen(5);
          onClose();
        },
      },
    ];

    for (const m of summary.metrics) {
      out.push({
        id: `m-${m.metric_code}`,
        group: "Verified Metrics (Jump to PDF)",
        title: m.metric_name,
        subtitle: `${m.metric_code} · ${m.sheet_target}!${m.excel_cell} · ${m.lineage_note}`,
        badge: m.display_value,
        icon: <FileSpreadsheet className="w-4 h-4 text-emerald-400" />,
        run: () => {
          onJumpMetric(m.metric_code);
          onClose();
        },
      });
    }

    for (const c of summary.compliance) {
      out.push({
        id: `p-${c.rule_id}`,
        group: "Policy & RBI CME Rules",
        title: `${c.rule_id} — ${c.rule_name}`,
        subtitle: `${c.policy_clause} · Actual: ${c.actual_value}`,
        badge: c.status,
        icon: <ShieldCheck className="w-4 h-4 text-[#EC691F]" />,
        run: () => {
          onOpenScreen(4);
          onClose();
        },
      });
    }

    return out;
  }, [summary, onClose, onJumpMetric, onOpenCopilot, onOpenScreen]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items.slice(0, 12);
    return items
      .filter(
        (it) =>
          it.title.toLowerCase().includes(q) ||
          it.subtitle.toLowerCase().includes(q) ||
          (it.badge || "").toLowerCase().includes(q)
      )
      .slice(0, 14);
  }, [items, query]);

  useEffect(() => {
    setCursor(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setCursor((c) => Math.min(filtered.length - 1, c + 1));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setCursor((c) => Math.max(0, c - 1));
      } else if (e.key === "Enter" && filtered[cursor]) {
        e.preventDefault();
        filtered[cursor].run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, filtered, cursor, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-start justify-center pt-[12vh] px-4">
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-xl rounded-2xl bg-[#161126] border border-purple-400/25 shadow-[0_24px_80px_rgba(0,0,0,0.75)] overflow-hidden">
        <div className="px-4 py-3 border-b border-purple-400/15 flex items-center gap-3">
          <Search className="w-4 h-4 text-[#EC691F] shrink-0" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to metric (P/E, OCF, NWC), policy rule, or screen..."
            className="flex-1 bg-transparent text-sm text-white placeholder:text-[#7F759C] outline-none"
          />
          <button onClick={onClose} className="p-1 rounded-lg hover:bg-white/10 text-[#9D94B8]">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-[380px] overflow-auto p-2 pb-3 space-y-1">
          {filtered.map((item, idx) => {
            const active = idx === cursor;
            return (
              <button
                key={item.id}
                onMouseEnter={() => setCursor(idx)}
                onClick={item.run}
                className={`w-full text-left px-3 py-2.5 rounded-xl flex items-center justify-between gap-3 transition-colors ${
                  active
                    ? "bg-[#42265E]/65 border border-[#EC691F]/45"
                    : "border border-transparent hover:bg-[#1E1733]"
                }`}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div className="w-8 h-8 rounded-lg bg-[#1F1835] border border-purple-400/15 flex items-center justify-center shrink-0">
                    {item.icon}
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-white truncate">{item.title}</div>
                    <div className="text-[11px] text-[#9D94B8] truncate">{item.subtitle}</div>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {item.badge && (
                    <span className="px-2 py-0.5 rounded-md bg-[#0E0B18] border border-purple-400/20 font-mono text-[11px] text-[#F3F0FA]">
                      {item.badge}
                    </span>
                  )}
                  <ArrowRight className={`w-3.5 h-3.5 ${active ? "text-[#EC691F]" : "text-[#5D5378]"}`} />
                </div>
              </button>
            );
          })}
          {filtered.length === 0 && (
            <div className="py-10 text-center text-xs text-[#8D83A8]">
              No matching metrics, rules, or screens found.
            </div>
          )}
        </div>

        <div className="px-4 py-2 border-t border-purple-400/15 bg-[#100C1C] flex items-center justify-between text-[10.5px] font-mono text-[#8A80A6]">
          <span>↑↓ Navigate · ↵ Jump · Esc Close</span>
          <span>AU Nirnay Quick Jump</span>
        </div>
      </div>
    </div>
  );
};
