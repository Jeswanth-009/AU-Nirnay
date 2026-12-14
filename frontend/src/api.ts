export const API_BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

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

export interface DealSummary {
  deal: {
    deal_id: string;
    issuer_name: string;
    as_of_date: string;
    current_version: string;
    overall_policy_status: string;
    approval_status: string;
    maker_id: string | null;
    checker_id: string | null;
  };
  app_mode: string;
  parity_summary: { passed: number; total: number; max_delta: string };
  documents: any[];
  metrics: MetricItem[];
  compliance: any[];
  exceptions: any[];
  ocr_items: any[];
  comments: any[];
  audit_events: any[];
  audit_chain: { intact: boolean; total: number; head_hash: string | null };
}

export async function fetchSummary(dealId = "TONBO-2026"): Promise<DealSummary> {
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/summary`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function postJson(
  path: string,
  body: Record<string, any>,
  actorId: string,
  actorRole: "MAKER" | "CHECKER"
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
  actorId: string
): Promise<any> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("doc_type", docType);
  fd.append("confidentiality", confidentiality);
  if (retrievalTs) fd.append("retrieval_ts", retrievalTs);
  const res = await fetch(`${API_BASE}/api/v1/deals/${dealId}/ingest`, {
    method: "POST",
    headers: { "X-Actor-Id": actorId },
    body: fd,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}
