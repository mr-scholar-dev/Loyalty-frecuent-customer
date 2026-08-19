"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { hasPaidAccess } from "@/lib/supabase/auth";

/**
 * Cliente Frecuente 2.0 · server actions para facturas (comprobantes).
 *
 * En Fase 2 el proveedor efectivo es `internal` — folio propio, sin firma
 * fiscal. Fase 3 conecta `hacienda_cr` cambiando solo el argumento del RPC.
 */

export type EmitInvoiceResult =
  | { ok: true; invoiceId: string; folio: string }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "sale_voided"
        | "invoice_exists"
        | "not_found"
        | "error";
    };

export type VoidInvoiceResult =
  | { ok: true }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "reason_required"
        | "already_voided"
        | "not_found"
        | "error";
    };

function revalidate(): void {
  revalidatePath("/dashboard/sales");
  revalidatePath("/dashboard/invoices");
  revalidatePath("/dashboard/audit");
}

/** Emit an invoice for an already-completed sale (idempotent by sale_id). */
export async function emitInvoiceAction(
  saleId: string,
  provider: "internal" | "hacienda_cr" | "external" = "internal",
  externalId: string | null = null,
): Promise<EmitInvoiceResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("invoice_emit", {
    p_sale_id: saleId,
    p_provider: provider,
    p_external_id: externalId,
  });
  if (error) {
    if (/not_authorized|permission|denied/i.test(error.message))
      return { ok: false, reason: "not_authorized" };
    if (/sale_voided/.test(error.message))
      return { ok: false, reason: "sale_voided" };
    if (/invoice_exists/.test(error.message))
      return { ok: false, reason: "invoice_exists" };
    if (/sale_not_found|not_found/.test(error.message))
      return { ok: false, reason: "not_found" };
    return { ok: false, reason: "error" };
  }
  if (
    typeof data !== "object" ||
    data === null ||
    !("invoice_id" in data) ||
    !("folio" in data)
  ) {
    return { ok: false, reason: "error" };
  }
  const row = data as { invoice_id: string; folio: string };
  revalidate();
  return { ok: true, invoiceId: row.invoice_id, folio: row.folio };
}

/** Void an invoice (logical reversal, keeps the row for audit). */
export async function voidInvoiceAction(
  invoiceId: string,
  reason: string,
): Promise<VoidInvoiceResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  if (!reason.trim()) return { ok: false, reason: "reason_required" };
  const supabase = await createClient();
  const { error } = await supabase.rpc("invoice_void", {
    p_invoice_id: invoiceId,
    p_reason: reason,
  });
  if (error) {
    if (/not_authorized|permission|denied/i.test(error.message))
      return { ok: false, reason: "not_authorized" };
    if (/reason_required/.test(error.message))
      return { ok: false, reason: "reason_required" };
    if (/already_voided/.test(error.message))
      return { ok: false, reason: "already_voided" };
    if (/invoice_not_found|not_found/.test(error.message))
      return { ok: false, reason: "not_found" };
    return { ok: false, reason: "error" };
  }
  revalidate();
  return { ok: true };
}
