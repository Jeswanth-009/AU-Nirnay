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
  };
  app_mode: string;
  active_role?: ActorRole;
  readonly_mode?: boolean;
  parity_summary: { passed: number; total: number; max_delta: string };
  documents: any[];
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
}

export async function fetchDeals(): Promise<DealListItem[]> {
  const res = await fetch(`${API_BASE}/api/v1/deals`);
  if (!res.ok) throw new Error(await res.text());
  const data = await res.json();
  return data.deals || [];
}

export async function fetchSummary(
  dealId = "TONBO-2026",
  actorRole: ActorRole = "MAKER"
): Promise<DealSummary> {
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/summary`, {
    headers: { "X-Actor-Role": actorRole },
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
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/diff?${q.toString()}`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function postJson(
  path: string,
  body: Record<string, any>,
  actorId: string,
  actorRole: ActorRole
): Promise<any> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Actor-Id": actorId,
      "X-Actor-Role": actorRole,
    },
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
  actorId: string,
  actorRole: ActorRole = "MAKER"
): Promise<any> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("doc_type", docType);
  fd.append("confidentiality", confidentiality);
  if (retrievalTs) fd.append("retrieval_ts", retrievalTs);
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/ingest`, {
    method: "POST",
    headers: {
      "X-Actor-Id": actorId,
      "X-Actor-Role": actorRole,
    },
    body: fd,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}
