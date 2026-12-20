export const API_BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

export type ActorRole = "MAKER" | "CHECKER" | "AUDITOR_READONLY";

export interface PdfBBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  pageWidth: number;
  pageHeight: number;
}

export interface LineageField {
  field_id: string;
  field_name: string;
  raw_value: string;
  unit: string;
  period: string;
  period_date: string;
  basis: string;
  source_doc_id: string;
  file_name: string;
  detected_type: string;
  printed_page: string | null;
  pdf_page: number;
  confidence: number;
  bbox: PdfBBox | null;
}

export interface MetricItem {
  metric_id: string;
  metric_code: string;
  sheet_target: "02_Financials" | "08_Guard_Tests";
  excel_cell: string;
  metric_name: string;
  display_value: string;
  formula_excel: string;
  libreoffice_value: string;
  parity_delta: string;
  parity_passed: number;
  lineage_note: string;
  exception_status: string;
  lineage_fields: LineageField[];
}

export interface DealListItem {
  deal_id: string;
  issuer_name: string;
  as_of_date: string;
  profile: string;
  current_version: string;
  overall_policy_status: string;
  approval_status: string;
  doc_count: number;
  updated_at: string;
}

export interface FieldOverrideItem {
  override_id: string;
  deal_id: string;
  version: string;
  field_name: string;
  period: string;
  original_value: string | null;
  override_value: string;
  unit: string;
  reviewer_id: string;
  reason: string;
  created_at: string;
}

export interface ReviewerCommentItem {
  comment_id: string;
  deal_id: string;
  target_type: string;
  target_id: string;
  author_id: string;
  author_role: string;
  body: string;
  created_at: string;
}

export interface IcSectionItem {
  section_id: string;
  deal_id: string;
  version: string;
  section_number: number;
  section_name: string;
  verified_facts: string[];
  calculated_facts: string[];
  narrative_ai_synth: string;
  claim_verifier_passed: number;
  dropped_claims: string[];
  sources: string[];
  reviewer_status: string;
}

export interface VersionDiffResponse {
  from_version: string;
  to_version: string;
  metrics_changed: Array<{
    metric_code: string;
    metric_name: string;
    before: string | null;
    after: string | null;
    status_before: string | null;
    status_after: string | null;
  }>;
  compliance_changed: Array<{
    rule_id: string;
    rule_name: string;
    status_before: string | null;
    status_after: string | null;
    actual_before: string | null;
    actual_after: string | null;
  }>;
  exceptions_changed: Array<{
    base_id: string;
    change: string;
    before: string | null;
    after: string | null;
  }>;
  overrides_applied: FieldOverrideItem[];
}

export interface FilingDeltaItem {
  field_name: string;
  label: string;
  period: string;
  drhp_value: string;
  rhp_value: string;
  drhp_display: string;
  rhp_display: string;
  pct_change: number | null;
  direction: "UP" | "DOWN" | "CHANGED";
  severity: "HIGH" | "MEDIUM" | "INFO";
  drhp_citation: string;
  rhp_citation: string;
  rhp_doc_id: string;
  rhp_pdf_page: number;
  commentary: string;
}

export interface ForensicFlagItem {
  flag_id: string;
  title: string;
  severity: "HIGH" | "MEDIUM" | "INFO";
  category: string;
  metric_code: string;
  headline: string;
  detail: string;
  citation: string;
}

export interface ForensicRadar {
  flags: ForensicFlagItem[];
  high_count: number;
  medium_count: number;
  peer_benchmark: {
    peer_count?: number;
    issuer_pe?: number;
    peer_median_pe?: number;
    peer_min_pe?: number;
    peer_max_pe?: number;
    vs_median_pct?: number;
    positioning?: "DISCOUNT" | "PREMIUM" | "IN_LINE";
  };
}

export interface AnchorSebiAudit {
  available: boolean;
  total_shares: number;
  total_amount_cr: number;
  investor_rows: number;
  mf_scheme_rows?: number;
  insurer_scheme_rows?: number;
  mix?: {
    mf_shares: number;
    mf_cr: number;
    mf_pct: number;
    insurer_shares: number;
    insurer_cr: number;
    insurer_pct: number;
    domestic_inst_pct: number;
    fpi_other_shares: number;
    fpi_other_cr: number;
    fpi_other_pct: number;
    top5_pct: number;
  };
  sebi_nov2025_checks?: {
    mf_floor_33_33: { actual_pct: number; threshold_pct: number; status: string };
    insurer_pension_floor_6_67: { actual_pct: number; threshold_pct: number; status: string };
    combined_domestic_40_00: { actual_pct: number; threshold_pct: number; status: string };
    min_ticket_5cr_audit: {
      threshold_cr: number;
      rows_below_5cr: number;
      total_rows: number;
      note: string;
    };
    slab_investor_cap: {
      book_size_cr: number;
      slab_limit: number;
      observed_rows: number;
      note: string;
    };
  };
  lockin_overhang?: {
    day_30_tranche: { unlock_pct: number; shares: number; total_cr: number; fpi_cr: number; domestic_inst_cr: number };
    day_90_tranche: { unlock_pct: number; shares: number; total_cr: number; fpi_cr: number; domestic_inst_cr: number };
    fpi_exit_watch: boolean;
    watch_note: string;
  };
  top5_investors?: Array<{ sno: number; investor_name: string; shares: number; amount_cr: number; pct_of_book: number }>;
}

export interface FinancialTrajectoryPoint {
  period: string;
  revenue_cr: number | null;
  pat_cr: number | null;
  ocf_cr: number | null;
}

export interface SensitivityInputs {
  post_shares: number | null;
  offer_shares: number | null;
  cap_price: number | null;
  floor_price: number | null;
  eps_fy26: number | null;
  nav_fy26: number | null;
  debt_fy26_cr: number;
  cash_fy26_cr: number;
  ebitda_fy26_cr: number | null;
}

export interface SellingShareholderRow {
  id: number;
  deal_id: string;
  shareholder_name: string;
  category: string;
  shares_offered: number | null;
  waca_inr: string | null;
  waca_display: string;
  exit_multiple_display: string;
  exit_multiple_numeric: string | null;
  pdf_page: number | null;
  source_file: string | null;
}

export interface BoardDirectorRow {
  id: number;
  deal_id: string;
  director_name: string;
  designation: string;
  category: string;
  din: string | null;
  pdf_page: number | null;
  source_file: string | null;
}

export interface LifecycleStageItem {
  code: string;
  label: string;
}

export interface EvidenceEdge {
  src_type: string;
  src_id: string;
  dst_type: string;
  dst_id: string;
  relation: string;
  meta: Record<string, any>;
}

export interface EvidenceGraphResponse {
  deal_id: string;
  version: string;
  root_node_id: string;
  hops_connected: string[];
  upstream_lineage: EvidenceEdge[];
  downstream_impact: EvidenceEdge[];
}

export interface DealSummary {
  deal: {
    deal_id: string;
    issuer_name: string;
    as_of_date: string;
    profile?: string;
    current_version: string;
    overall_policy_status: string;
    approval_status: string;
    maker_id: string | null;
    checker_id: string | null;
    stale_watermark?: number;
    stale_watermark_note?: string | null;
    proposed_bid_cr?: string;
    bid_price?: string | null;
    bid_route?: string;
    stop_loss_waiver?: number;
    bank_mode?: "AU_SFB" | "AU_UNIVERSAL_TRANSITION";
  };
  app_mode: string;
  active_role?: ActorRole;
  readonly_mode?: boolean;
  parity_summary: { passed: number; total: number; max_delta: string };
  documents: any[];
  extracted_fields?: any[];
  metrics: MetricItem[];
  compliance: any[];
  exceptions: any[];
  ocr_items: any[];
  comments: ReviewerCommentItem[];
  audit_events: any[];
  audit_chain: { intact: boolean; total: number; head_hash: string | null };
  listed_peers?: any[];
  anchor_allocations?: any[];
  narrative_facts?: any[];
  ic_sections?: IcSectionItem[];
  versions?: any[];
  overrides?: FieldOverrideItem[];
  filing_deltas?: FilingDeltaItem[];
  anchor_sebi_audit?: AnchorSebiAudit;
  forensic_radar?: ForensicRadar;
  financial_trajectory?: FinancialTrajectoryPoint[];
  sensitivity_inputs?: SensitivityInputs;
  au_treasury?: AuTreasuryWorking;
  au_policy_suite?: AuPolicySuite;
  selling_shareholders?: SellingShareholderRow[];
  board_directors?: BoardDirectorRow[];
  lifecycle_stage?: string;
  lifecycle_stages?: LifecycleStageItem[];
}

export interface AuProRataRow {
  oversub_x: number;
  allot_shares: number;
  allot_cr: number;
  cost_of_funds_cr: number;
  gross_gain_cr: number | null;
  net_gain_cr: number | null;
  annualized_return_pct: number | null;
}

export interface AuTreasuryWorking {
  lot_size: number;
  snapped_lots: number;
  snapped_shares: number;
  max_qib_shares: number;
  within_max_qib_cap: boolean | null;
  application_bid_cr: string;
  application_bid_exact_cr: string;
  money_blocked_days: number;
  treps_rate_pct: string;
  fd_7d_rate_pct: string;
  funding_spread_pct: string;
  fd_placement_cr: string;
  current_account_cr: string;
  cost_of_funds_cr: string;
  cost_of_funds_lakhs: string;
  total_outlay_cr: string;
  expected_oversub_x: string;
  expected_allotment_shares: number;
  expected_allotment_cr: string;
  expected_allotment_50x_cr: string;
  stop_loss_per_share: string;
  stop_loss_trigger_price: string;
  mat_80pct_trigger_price: string;
  gmp_inr: string | null;
  gmp_premium_pct: string | null;
  gmp_source: string | null;
  gmp_timestamp: string | null;
  gmp_caveat: string | null;
  pro_rata_matrix: AuProRataRow[];
}

export interface AuPolicyRule {
  rule_id: string;
  group: "MANDATORY" | "QUALITATIVE" | "EXPOSURE_LIMIT";
  rule_name: string;
  policy_clause: string;
  threshold_expr: string;
  actual_value: string;
  headroom_value: string;
  status: string;
  note?: string;
}

export interface AuCapitalGauges {
  mb_15pct_cap_cr: number;
  mb_15pct_used_cr: number;
  mb_15pct_headroom_cr: number;
  mb_15pct_util_pct: number;
  dir_20pct_cap_cr: number;
  dir_20pct_used_cr: number;
  dir_20pct_headroom_cr: number;
  dir_20pct_util_pct: number;
  allot_50cr_used_cr: number;
  allot_50cr_util_pct: number;
  bank_1pct_used_pct: number;
}

export interface BankDeskExposure {
  exposure_id: string;
  deal_id: string | null;
  issuer_name: string;
  category: string;
  committed_bid_cr: string;
  expected_allotment_cr: string;
  status: string;
  updated_by: string;
  updated_at: string;
}

export interface BankDeskSnapshot {
  capital_base: {
    paid_up_cap_reserves_cr: string;
    net_worth_cr: string;
    capital_funds_cr: string;
    sep_cme_existing_cr: string;
  };
  limits_cr: {
    agg_cme_40_cap: string;
    direct_cme_20_cap: string;
    mainboard_15_cap: string;
    single_scrip_10_cap: string;
    sme_1_5_cap: string;
  };
  active_exposures_cr: {
    existing_equity: string;
    mainboard_pipeline: string;
    sme_pipeline: string;
    total_direct_pipeline: string;
  };
  available_headroom_cr: {
    direct_cme_20: string;
    mainboard_15: string;
    sme_1_5: string;
  };
  policy_governance: {
    policy_version: string;
    policy_verified_by_human: boolean;
    policy_verified_by: string | null;
    policy_verified_at: string | null;
    policy_source_ref: string | null;
  };
  exposures: BankDeskExposure[];
}

export interface AuPolicySuite {
  policy_version: string;
  rule_version?: string;
  policy_verified_by_human?: boolean;
  desk_snapshot?: BankDeskSnapshot;
  profile: string;
  bank_mode?: string;
  rules: AuPolicyRule[];
  overall_status: string;
  pass_count: number;
  fail_count: number;
  manual_count: number;
  capital_gauges: AuCapitalGauges;
  governance: {
    mainboard_committee: string[];
    sme_committee: string[];
    final_approving_authority: string;
    deviation_authority: string;
    post_investment_surveillance: string;
    mtm_valuation_policy: string;
  };
}

let _accessToken: string | null = null;

export const DEMO_PERSONA_CREDENTIALS: Record<ActorRole, { username: string; password: string }> = {
  MAKER: { username: "maker_dcm_01", password: import.meta.env.VITE_MAKER_PASS || "AU-Maker#2026" },
  CHECKER: { username: "checker_dcm_02", password: import.meta.env.VITE_CHECKER_PASS || "AU-Checker#2026" },
  AUDITOR_READONLY: { username: "auditor_acb_01", password: import.meta.env.VITE_AUDITOR_PASS || "AU-Auditor#2026" },
};

export function getAccessToken(): string | null {
  return _accessToken;
}

export function withAuthToken(url: string): string {
  if (!_accessToken) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(_accessToken)}`;
}

export async function loginAsPersona(role: ActorRole): Promise<{ actor_id: string; role: ActorRole; display_name: string }> {
  const creds = DEMO_PERSONA_CREDENTIALS[role];
  const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(creds),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Authentication failed" }));
    throw new Error(err.detail || `Login failed (${res.status})`);
  }
  const data = await res.json();
  _accessToken = data.access_token;
  return data.user;
}

export async function logoutSession(): Promise<void> {
  if (!_accessToken) return;
  await fetch(`${API_BASE}/api/v1/auth/logout`, {
    method: "POST",
    headers: { Authorization: `Bearer ${_accessToken}` },
  }).catch(() => {});
  _accessToken = null;
}

function _authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  if (_accessToken) headers["Authorization"] = `Bearer ${_accessToken}`;
  return headers;
}

export async function fetchDeals(): Promise<DealListItem[]> {
  const res = await fetch(`${API_BASE}/api/v1/deals`, { headers: _authHeaders() });
  if (!res.ok) throw new Error(await res.text());
  const data = await res.json();
  return data.deals || [];
}

export async function fetchSummary(
  dealId = "TONBO-2026",
  _actorRole: ActorRole = "MAKER"
): Promise<DealSummary> {
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/summary`, {
    headers: _authHeaders(),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function fetchVersionDiff(
  dealId: string,
  fromVer: string,
  toVer: string
): Promise<VersionDiffResponse> {
  const q = new URLSearchParams({ from_ver: fromVer, to_ver: toVer });
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/diff?${q.toString()}`, {
    headers: _authHeaders(),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function postJson(
  path: string,
  body: Record<string, any>,
  _actorId: string,
  _actorRole: ActorRole
): Promise<any> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: _authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export async function uploadDocument(
  dealId: string,
  file: File,
  docType: string,
  confidentiality: string,
  retrievalTs: string,
  _actorId: string,
  _actorRole: ActorRole = "MAKER",
  sourceOwner = "Issuer / BRLM"
): Promise<any> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("doc_type", docType);
  fd.append("confidentiality", confidentiality);
  fd.append("source_owner", sourceOwner);
  if (retrievalTs) fd.append("retrieval_ts", retrievalTs);
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/ingest`, {
    method: "POST",
    headers: _authHeaders(),
    body: fd,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export interface CopilotCitation {
  doc_id: string;
  file_name: string;
  detected_type: string;
  printed_page: string;
  pdf_page: number;
  snippet: string;
  bbox: PdfBBox | null;
}

export interface CopilotResponse {
  deal_id: string;
  version: string;
  question: string;
  answer: string;
  engine_used: string;
  claim_verifier_passed: boolean;
  unbound_stripped: string[];
  governance_blocked: boolean;
  citations: CopilotCitation[];
  latency_ms: number;
}

export async function askCopilot(
  dealId: string,
  question: string,
  useLlm: boolean,
  _actorRole: ActorRole
): Promise<CopilotResponse> {
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/ask`, {
    method: "POST",
    headers: _authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ question, use_llm: useLlm }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export async function fetchEvidenceGraph(
  dealId: string,
  nodeId: string,
  version?: string
): Promise<EvidenceGraphResponse> {
  const qs = version ? `?version=${encodeURIComponent(version)}` : "";
  const res = await fetch(
    `${API_BASE}/api/v1/deals/${dealId}/evidence-graph/${encodeURIComponent(nodeId)}${qs}`,
    { headers: _authHeaders() }
  );
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export async function updateDealLifecycle(
  dealId: string,
  stage: string,
  note = ""
): Promise<{ deal_id: string; lifecycle_stage: string }> {
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/lifecycle`, {
    method: "POST",
    headers: _authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ stage, note }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export async function downloadAuthenticatedArtifact(
  dealId: string,
  artifactType: string,
  version?: string
): Promise<void> {
  const qs = version ? `?version=${encodeURIComponent(version)}` : "";
  const res = await fetch(
    `${API_BASE}/api/v1/deals/${dealId}/download/${encodeURIComponent(artifactType)}${qs}`,
    { headers: _authHeaders() }
  );
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.detail?.message || err.detail || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") || "";
  const m = cd.match(/filename="?([^"]+)"?/i);
  const filename = m ? m[1] : `${dealId}_${artifactType}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
