export type Row = Record<string, unknown>;
export type Overview = Record<"requisitions"|"suppliers"|"quotations"|"documents_processed"|"pending_reviews"|"anomalies"|"quotation_lines"|"document_exceptions", number>;
export interface Requisition { requisition_id: string; created_at: string; requester_department: string; status: string; }
export interface PolicyRuntime { configured_provider: string; configured_model: string|null; last_run: {provider:string; model:string|null; embedding_backend:string; provider_fallback:boolean}|null; }
export interface DocumentSummary { synthetic?:boolean; extraction_status?:string|null; review_status?:string|null; document_id: string; source_filename: string; file_format: string; size_bytes: number; status: string; created_at: string; }
export interface Execution { execution_id: string; workflow_id: string; agent_name: string; status: "started"|"succeeded"|"failed"|"skipped"; duration_ms: number|null; error_code: string|null; output: Row; created_at: string; }
export interface Score { supplier_id: string; supplier_name: string; weighted_score: number; price_score: number; delivery_score: number; quality_score: number|null; eligible_quote_line_ids: string[]; late_quote_ids: string[]; quote_lines: Row[]; }
export interface Ranking { rankings: Score[]; recommended_supplier_id: string|null; }
export interface Citation { rule_id: string; text: string; effective_from: string; }
export interface PolicyTable { title: string; columns: string[]; rows: string[][]; rule_id: string; }
export interface PolicyAnswer { tables: PolicyTable[]; answer: string; sources: Citation[]; provider: string; provider_fallback: boolean; embedding_backend: string; insufficient_context: boolean; }
export interface Decision { explanation: string; selected_supplier_id?: string; warnings?: string[]; competitive_quote_rule_id?: string; alternatives?: Score[]; evidence?: { workflow_id?: string; policy_sources?: Citation[]; anomaly_findings?: Row[]; documents?: Row[] }; }
export interface Recommendation { recommendation_id: string; requisition_id: string; outcome: string; review_status: string; created_at: string; selected_quote_id?: string; details: Decision; }
export interface Pending extends Omit<Recommendation,"details"> { details_json: string; }
export interface Finding { quote_line_id: string; anomaly_score: number; severity: string; explanation: string; features: {log_relative_unit_price?: number}; }
export interface QuoteLine extends Row { quote_id: string; quote_line_id: string; supplier_name: string; sku: string; unit_price_paise: number; line_total_paise: number; }
export interface FieldEvidence { validated_value: unknown; original_value?: unknown; validation_status?: string; source_references?: Row[]; }
export interface Extraction { document: DocumentSummary; status: string; quotation: Record<string, FieldEvidence|Record<string, FieldEvidence|null>[]|null>|null; quotations?: NonNullable<Extraction["quotation"]>[]; issues: Row[]; }
