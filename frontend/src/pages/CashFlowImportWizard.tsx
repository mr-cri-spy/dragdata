import { useMemo, useRef, useState } from "react";
import { AlertCircle, ArrowRight, CheckCircle2, FileSpreadsheet, FileUp, LoaderCircle, X } from "lucide-react";
import { ApiError, post, postFile } from "../api";
import { Badge, useAction, useToast } from "../components/ui";

export type RecordType = "order" | "delivery" | "invoice" | "payment" | "bank";

interface ExtractedTable {
  name: string;
  part: string;
  record_type_hint?: RecordType;
  columns: string[];
  row_count: number;
  rows: Record<string, unknown>[];
  locations: Record<string, unknown>[];
  notes: string[];
}
interface FilePreview {
  filename: string;
  format: string;
  row_limit: number;
  warnings: string[];
  tables: ExtractedTable[];
}
interface FieldSpec {
  key: string;
  label: string;
  required?: boolean;
  aliases: string[];
}
interface ImportResult {
  records_inserted: number;
  records_updated: number;
  records_skipped: number;
  skipped_because: string;
  day_first_assumed: boolean;
}
interface ImportRecord {
  record_type: RecordType;
  external_id: string;
  source_file: string;
  origin: "imported";
  attributes: Record<string, unknown>;
}

export const RECORD_TYPES: { value: RecordType; label: string }[] = [
  { value: "order", label: "Sales orders / purchase orders" },
  { value: "delivery", label: "Delivery challans / proof of delivery" },
  { value: "invoice", label: "Sales invoices" },
  { value: "payment", label: "Receipts from the books" },
  { value: "bank", label: "Bank statement" },
];
export const FIELDS: Record<RecordType, FieldSpec[]> = {
  order: [
    { key: "external_id", label: "Order ID", required: true, aliases: ["order id", "sales order", "sales order id", "so number", "so no", "order number", "order no", "order ref"] },
    { key: "order_ref", label: "Order reference", aliases: ["order ref", "order reference", "sales order ref", "so reference"] },
    { key: "customer", label: "Customer", aliases: ["customer name", "buyer", "account name", "client"] },
    { key: "po_ref", label: "Customer PO reference", aliases: ["po number", "po no", "po reference", "purchase order", "purchase order number", "customer po"] },
    { key: "po_amount", label: "PO amount (₹)", aliases: ["po amount", "po value", "order value", "purchase order amount", "total amount"] },
    { key: "order_date", label: "Order date", aliases: ["order date", "po date", "sales date"] },
  ],
  delivery: [
    { key: "external_id", label: "Delivery note ID", required: true, aliases: ["delivery id", "delivery note", "delivery note number", "challan no", "challan number", "dn number", "dn no", "dispatch id"] },
    { key: "order_ref", label: "Sales order reference", required: true, aliases: ["order ref", "order reference", "sales order", "sales order id", "so number", "so no", "order number"] },
    { key: "customer", label: "Customer", aliases: ["customer name", "buyer", "account name", "client"] },
    { key: "delivered_amount", label: "Delivered value (₹)", required: true, aliases: ["delivered amount", "delivery value", "dispatch value", "amount delivered", "total amount"] },
    { key: "delivery_date", label: "Delivery date", aliases: ["delivery date", "delivered on", "dispatch date"] },
    { key: "pod_ref", label: "Proof-of-delivery reference", required: true, aliases: ["pod", "pod ref", "pod number", "proof of delivery", "acknowledgement no", "customer acknowledgement"] },
  ],
  invoice: [
    { key: "external_id", label: "Unique source row ID (optional)", aliases: ["record id", "document id", "row id", "source row id", "internal id", "tally voucher id"] },
    { key: "invoice_number", label: "Invoice number", required: true, aliases: ["invoice number", "invoice no", "invoice #", "bill number", "bill no", "tax invoice number", "document number"] },
    { key: "order_ref", label: "Sales order reference", aliases: ["order ref", "sales order", "sales order id", "so number", "so no", "order number"] },
    { key: "customer", label: "Customer", aliases: ["customer name", "buyer", "account name", "client"] },
    { key: "po_ref", label: "Customer PO reference", aliases: ["po number", "po no", "po reference", "purchase order", "customer po"] },
    { key: "invoice_amount", label: "Invoice amount (₹)", required: true, aliases: ["invoice amount", "invoice value", "bill amount", "total invoice", "grand total", "total amount", "taxable plus tax"] },
    { key: "paid_amount", label: "Amount paid (₹)", aliases: ["paid amount", "amount received", "amount paid", "allocated payment", "received amount"] },
    { key: "invoice_date", label: "Invoice date", aliases: ["invoice date", "bill date", "document date"] },
    { key: "due_date", label: "Due date", aliases: ["due date", "payment due date", "pay by", "credit due date"] },
  ],
  payment: [
    { key: "external_id", label: "Payment record ID", required: true, aliases: ["payment id", "transaction id", "receipt id", "bank row id", "utr", "reference id", "tally voucher id", "receipt no", "receipt number", "voucher no", "voucher number"] },
    { key: "payment_ref", label: "Payment reference", aliases: ["payment ref", "receipt number", "receipt no", "utr", "bank reference", "transaction reference"] },
    { key: "invoice_ref", label: "Invoice reference", aliases: ["invoice ref", "invoice number", "invoice no", "bill reference", "against invoice"] },
    { key: "order_ref", label: "Sales order reference", aliases: ["order ref", "order reference", "sales order", "so number", "order number"] },
    { key: "customer", label: "Customer / remitter", aliases: ["customer name", "remitter", "payer", "account name", "client"] },
    { key: "payment_amount", label: "Payment amount (₹)", required: true, aliases: ["payment amount", "amount received", "credit amount", "deposit", "amount", "credit"] },
    { key: "payment_date", label: "Payment date", aliases: ["payment date", "receipt date", "voucher date", "value date", "transaction date", "credit date", "date"] },
    { key: "bank_ref", label: "Bank reference / UTR", aliases: ["bank ref", "bank reference", "utr number", "utr", "bank narration", "transaction reference"] },
  ],
  bank: [
    { key: "payment_date", label: "Date", required: true, aliases: ["date", "txn date", "tran date", "transaction date", "value date", "value dt", "posting date"] },
    { key: "narration", label: "Narration", required: true, aliases: ["description", "particulars", "details", "remarks", "transaction remarks", "transaction details", "transaction description"] },
    { key: "payment_amount", label: "Money received (₹)", required: true, aliases: ["deposit", "deposits", "deposit amt", "deposit amount", "deposit amount (inr)", "credit", "credits", "credit amount", "amount received", "amount", "amount (inr)", "transaction amount"] },
    { key: "side", label: "Credit or debit (if there is one amount column)", aliases: ["dr/cr", "cr/dr", "dr cr", "type", "transaction type", "debit/credit", "credit/debit"] },
    { key: "bank_ref", label: "Bank reference / UTR", aliases: ["ref no", "reference no", "reference number", "chq/ref no", "chq./ref.no.", "ref no./cheque no.", "cheque number", "utr", "utr number", "transaction id"] },
  ],
};

function normaliseHeader(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]/g, "");
}
/** The column for each field. Of several that fit, the name that stands first in the list of the field wins. */
export function suggestMappings(columns: string[], fields: FieldSpec[]): Record<string, string> {
  const result: Record<string, string> = {};
  for (const field of fields) {
    const accepted = [field.key, field.label, ...field.aliases].map(normaliseHeader);
    const names = columns.map(normaliseHeader);
    const best = accepted.find((name) => names.includes(name));
    result[field.key] = best === undefined ? "" : columns[names.indexOf(best)];
  }
  return result;
}
/** The kind chosen last, unless the columns only fit a bank statement, or fit receipts and speak of a receipt. */
function likelyType(columns: string[], chosen: RecordType): RecordType {
  const fits = (type: RecordType) => {
    const found = suggestMappings(columns, FIELDS[type]);
    return FIELDS[type].every((field) => !field.required || found[field.key]);
  };
  if (fits(chosen)) return chosen;
  if (fits("bank")) return "bank";
  return fits("payment") && columns.some((column) => normaliseHeader(column).startsWith("receipt")) ? "payment" : chosen;
}
function present(value: unknown): boolean {
  return value !== null && value !== undefined && String(value).trim() !== "";
}
function asText(value: unknown): string {
  if (value instanceof Date) return value.toISOString();
  return value === null || value === undefined ? "" : String(value).trim();
}

export function CashFlowImportWizard({ ws, canEdit, onImported }: {
  ws: string; canEdit: boolean; onImported: () => void;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<FilePreview | null>(null);
  const [tableIndex, setTableIndex] = useState(0);
  const [recordType, setRecordType] = useState<RecordType>("invoice");
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [skipInvalid, setSkipInvalid] = useState(false);
  const [unreadable, setUnreadable] = useState("");  // what the server said about rows it could not read
  const [skipUnreadable, setSkipUnreadable] = useState(false);
  const [open, setOpen] = useState(false);
  const { run, busy } = useAction();
  const toast = useToast();
  const readAgain = () => { setUnreadable(""); setSkipUnreadable(false); };

  const table = preview?.tables[tableIndex] ?? null;
  const fields = FIELDS[recordType];
  const requiredFields = fields.filter((field) => field.required);
  const mappedRequired = requiredFields.every((field) => Boolean(mapping[field.key]));
  const prepared = useMemo(() => {
    if (!table) return { records: [] as ImportRecord[], invalid: [] as number[], duplicates: 0, paidOut: 0 };
    const records: ImportRecord[] = [];
    const invalid: number[] = [];
    const seen = new Set<string>();
    let duplicates = 0;
    let paidOut = 0;
    table.rows.forEach((row, index) => {
      const values: Record<string, unknown> = {};
      for (const field of fields) {
        const column = mapping[field.key];
        if (column) values[field.key] = row[column];
      }
      if (recordType === "bank" && !present(values.payment_amount)) { paidOut += 1; return; }
      let externalId = asText(values.external_id);
      if (recordType === "bank") externalId = `row ${index + 1}`;  // the server works out an ID from what the line says
      if (!externalId && recordType === "invoice" && present(values.invoice_number)) {
        const location = table.locations[index] ?? { row: index + 2 };
        externalId = ["invoice-row", preview?.filename ?? file?.name ?? "file", String(location.sheet ?? location.page ?? ""), String(location.row ?? index + 2), asText(values.invoice_number)].join(":");
      }
      const missingRequired = requiredFields.some((field) => !present(values[field.key]));
      const identity = externalId.toLocaleLowerCase();
      if (!externalId || missingRequired || (identity && seen.has(identity))) {
        invalid.push(index);
        if (identity && seen.has(identity)) duplicates += 1;
        return;
      }
      seen.add(identity);
      const attributes: Record<string, unknown> = {};
      for (const field of fields) {
        if (field.key !== "external_id" && present(values[field.key])) {
          attributes[field.key] = values[field.key];
        }
      }
      if (recordType === "order" && !present(attributes.order_ref)) attributes.order_ref = externalId;
      if (recordType === "delivery" && !present(attributes.delivery_ref)) attributes.delivery_ref = externalId;
      if (recordType === "invoice" && !present(attributes.invoice_number)) attributes.invoice_number = externalId;
      if (recordType === "payment" && !present(attributes.payment_ref)) attributes.payment_ref = externalId;
      attributes._source_location = table.locations[index] ?? { row: index + 2 };
      attributes._source_columns = Object.fromEntries(
        fields.filter((field) => Boolean(mapping[field.key])).map((field) => [field.key, mapping[field.key]])
      );
      attributes._mapping_status = "user_confirmed";
      records.push({
        record_type: recordType,
        external_id: externalId,
        source_file: preview?.filename ?? file?.name ?? "uploaded-file",
        origin: "imported",
        attributes,
      });
    });
    return { records, invalid, duplicates, paidOut };
  }, [table, fields, mapping, requiredFields, recordType, preview?.filename, file?.name]);

  const close = () => {
    if (busy) return;
    setOpen(false);
    setFile(null);
    setPreview(null);
    setTableIndex(0);
    setMapping({});
    setSkipInvalid(false);
    readAgain();
  };

  const chooseFile = async (chosen: File) => {
    const extension = chosen.name.toLowerCase().split(".").pop();
    if (!["csv", "tsv", "xlsx", "xlsm", "xls", "pdf", "xml"].includes(extension ?? "")) {
      await run(async () => { throw new Error("Choose a CSV, TSV, XLSX, XLSM, XLS, PDF or TallyPrime XML file."); });
      return;
    }
    if (chosen.size === 0) {
      await run(async () => { throw new Error("The selected file is empty."); });
      return;
    }
    setFile(chosen);
    setPreview(null);
    setMapping({});
    readAgain();
    setOpen(true);
    const isTallyXml = extension === "xml";
    const result = await run(
      () => postFile<FilePreview>(
        `/workspaces/${ws}/cashflow/${isTallyXml ? "tally/preview" : "files/preview"}?filename=${encodeURIComponent(chosen.name)}`, chosen
      ),
      isTallyXml
        ? "TallyPrime XML export parsed. Review the suggested voucher mappings."
        : "File parsed. Review the suggested column mapping.",
    );
    if (result) {
      setPreview(result);
      setTableIndex(0);
      const first = result.tables[0];
      if (first) {
        const firstType = first.record_type_hint ?? likelyType(first.columns, recordType);
        setRecordType(firstType);
        setMapping(suggestMappings(first.columns, FIELDS[firstType]));
      }
    }
  };

  const changeType = (value: RecordType) => {
    readAgain();
    setRecordType(value);
    if (table) setMapping(suggestMappings(table.columns, FIELDS[value]));
  };

  const changeTable = (index: number) => {
    readAgain();
    setTableIndex(index);
    const next = preview?.tables[index];
    if (next) {
      const nextType = next.record_type_hint ?? likelyType(next.columns, recordType);
      setRecordType(nextType);
      setMapping(suggestMappings(next.columns, FIELDS[nextType]));
    }
  };

  const importMappedRows = async () => {
    const records = skipInvalid
      ? prepared.records
      : prepared.invalid.length === 0 ? prepared.records : [];
    if (!records.length || !mappedRequired) return;
    const result = await run(async () => {
      try {
        return await post<ImportResult>(`/workspaces/${ws}/cashflow/records/import`, { records, skip_unreadable: skipUnreadable });
      } catch (e) {
        if (e instanceof ApiError && e.status === 422) setUnreadable(e.message);
        throw e;
      }
    });
    if (result) {
      const rows = result.records_inserted + result.records_updated;
      toast([
        `Imported ${rows.toLocaleString()} rows and ran the checks again.`,
        result.records_skipped ? `Left out ${result.skipped_because}.` : "",
        result.day_first_assumed ? "Dates such as 03/04/2026 were read with the day first." : "",
      ].filter(Boolean).join(" "));
      onImported();
      close();
    }
  };

  return (
    <section className="panel cf-import-panel">
      <div className="panel-head cf-import-heading">
        <div>
          <h2>Import company records</h2>
          <p className="small muted">Map CSV / Excel data, a table in a PDF, or a read-only TallyPrime XML voucher export into the CashFlow order-to-cash model.</p>
        </div>
        <button className="btn primary" disabled={!canEdit || busy} onClick={() => fileInput.current?.click()}>
          <FileUp size={14} /> Choose CSV / Excel / PDF / Tally XML
        </button>
      </div>
      <input
        ref={fileInput}
        type="file"
        accept=".csv,.tsv,.xlsx,.xlsm,.xls,.pdf,.xml,application/pdf,text/csv,application/xml,text/xml,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel"
        aria-label="Choose cash-flow CSV, Excel, PDF or TallyPrime XML export"
        style={{ display: "none" }}
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          if (chosen) void chooseFile(chosen);
          event.target.value = "";
        }}
      />
      {!canEdit && <p className="small muted cf-import-footnote">An editor or workspace owner is required to import records.</p>}
      {busy && !preview && (
        <div className="cf-import-loading"><LoaderCircle size={16} className="spin" /> Reading the file and checking its structure…</div>
      )}
      {open && preview && (
        <div className="cf-import-wizard">
          <div className="cf-import-fileline">
            <span><FileSpreadsheet size={16} /> <strong>{preview.filename}</strong> <Badge>{preview.format.toUpperCase()}</Badge></span>
            <button className="btn ghost sm" onClick={close} disabled={busy} aria-label="Close import wizard"><X size={14} /></button>
          </div>
          {preview.warnings.length > 0 && (
            <div className="cf-import-warning"><AlertCircle size={15} /><span>{preview.warnings.join(" · ")}</span></div>
          )}
          {preview.tables.length > 1 && (
            <label className="field cf-import-table-select">
              <span>Sheet or table</span>
              <select className="input" value={tableIndex} onChange={(event) => changeTable(Number(event.target.value))}>
                {preview.tables.map((item, index) => (
                  <option key={item.name + index} value={index}>{item.name} · {item.row_count.toLocaleString()} rows</option>
                ))}
              </select>
            </label>
          )}
          {table && (
            <>
              <div className="cf-import-step">
                <div className="cf-import-step-title"><span>1</span><div><strong>What kind of records are these?</strong><small>Choose the record type for this sheet.</small></div></div>
                <label className="field">
                  <span>Record type</span>
                  <select className="input" value={recordType} onChange={(event) => changeType(event.target.value as RecordType)}>
                    {RECORD_TYPES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                  </select>
                </label>
              </div>
              <div className="cf-import-step">
                <div className="cf-import-step-title"><span>2</span><div><strong>Match your columns</strong><small>Suggested matches are editable. Required fields are marked.</small></div></div>
                <div className="cf-mapping-grid">
                  {fields.map((field) => (
                    <label className="field cf-map-field" key={field.key}>
                      <span>{field.label} {field.required && <em>Required</em>}</span>
                      <select
                        className="input"
                        value={mapping[field.key] ?? ""}
                        onChange={(event) => { readAgain(); setMapping((current) => ({ ...current, [field.key]: event.target.value })); }}
                      >
                        <option value="">Do not map</option>
                        {table.columns.map((column) => <option key={column} value={column}>{column}</option>)}
                      </select>
                    </label>
                  ))}
                </div>
              </div>
              <div className="cf-import-step">
                <div className="cf-import-step-title"><span>3</span><div><strong>Review the import</strong><small>Inspect a sample of the rows before they enter the workspace.</small></div></div>
                <div className="cf-import-stats">
                  <div><strong>{table.row_count.toLocaleString()}</strong><span>Rows found</span></div>
                  <div><strong>{prepared.records.length.toLocaleString()}</strong><span>Ready to import</span></div>
                  <div className={prepared.invalid.length ? "bad" : "good"}><strong>{prepared.invalid.length.toLocaleString()}</strong><span>Rows needing attention</span></div>
                </div>
                {!mappedRequired && (
                  <div className="cf-import-warning"><AlertCircle size={15} /><span>Map all required fields before importing.</span></div>
                )}
                {recordType === "bank" && mappedRequired && (
                  <p className="small muted">{prepared.paidOut > 0
                    ? `Rows left out because they show no money received: ${prepared.paidOut.toLocaleString()}.`
                    : mapping.side ? "Rows marked as debit are left out." : "Every row counts as money received, except amounts below zero or marked Dr. If payments out are in the same column, choose the credit or debit column."}</p>
                )}
                {prepared.duplicates > 0 && (
                  <div className="cf-import-warning"><AlertCircle size={15} /><span>{prepared.duplicates} duplicate record IDs detected in this sheet. Duplicate rows cannot be imported.</span></div>
                )}
                {prepared.invalid.length > 0 && (
                  <label className="cf-import-skip">
                    <input type="checkbox" checked={skipInvalid} onChange={(event) => setSkipInvalid(event.target.checked)} />
                    Skip {prepared.invalid.length} rows with missing required values or duplicate IDs; import only the valid rows.
                  </label>
                )}
                {unreadable && (
                  <>
                    <div className="cf-import-warning" role="alert"><AlertCircle size={15} /><span>{unreadable}</span></div>
                    <label className="cf-import-skip">
                      <input type="checkbox" checked={skipUnreadable} onChange={(event) => setSkipUnreadable(event.target.checked)} />
                      Leave out the rows whose amount or date cannot be read.
                    </label>
                  </>
                )}
                <div className="table-wrap cf-import-preview-table">
                  <table className="data">
                    <thead><tr><th>Source row</th><th>External ID</th>{fields.filter((item) => item.key !== "external_id" && mapping[item.key]).slice(0, 4).map((item) => <th key={item.key}>{item.label}</th>)}</tr></thead>
                    <tbody>
                      {table.rows.slice(0, 6).map((row, index) => (
                        <tr key={index}>
                          <td className="mono">{table.locations[index]?.page ? `Page ${String(table.locations[index].page)}, row ` : ""}{String(table.locations[index]?.row ?? table.locations[index]?.line ?? index + 2)}</td>
                          <td>{recordType === "bank" ? <span className="muted">Automatic</span> : mapping.external_id ? asText(row[mapping.external_id]) || <span className="muted">Blank</span> : <span className="muted">Not mapped</span>}</td>
                          {fields.filter((item) => item.key !== "external_id" && mapping[item.key]).slice(0, 4).map((item) => (
                            <td key={item.key}>{asText(row[mapping[item.key]]) || <span className="muted">—</span>}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {table.notes.length > 0 && <p className="xs muted">{table.notes.join(" · ")}</p>}
              </div>
              <div className="cf-import-footer">
                <span className="small muted">Import is workspace-scoped. Source filename and sheet/row locations are retained with each record.</span>
                <div className="row wrap">
                  <button className="btn" onClick={close} disabled={busy}>Cancel</button>
                  <button className="btn primary" onClick={importMappedRows} disabled={!canEdit || busy || !mappedRequired || prepared.records.length === 0 || (prepared.invalid.length > 0 && !skipInvalid) || (Boolean(unreadable) && !skipUnreadable)}>
                    {busy ? <LoaderCircle size={14} className="spin" /> : <CheckCircle2 size={14} />}
                    Import {prepared.records.length.toLocaleString()} rows <ArrowRight size={14} />
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}
