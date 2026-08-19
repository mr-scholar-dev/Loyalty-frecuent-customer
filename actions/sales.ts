"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { hasPaidAccess } from "@/lib/supabase/auth";

/**
 * Cliente Frecuente 2.0 · server actions para ventas.
 *
 * `sale_create` es la puerta canónica: registra líneas + pagos, actualiza las
 * proyecciones de la tarjeta y emite factura interna en la misma transacción.
 * Todas las validaciones (total, permisos, org) viven en el RPC.
 */

export interface SaleItemInput {
  name: string;
  productRef?: string | null;
  quantity: number;
  unitPriceCents: number;
  taxRateBps?: number;
}

export interface PaymentInput {
  method: "cash" | "card" | "transfer" | "sinpe" | "credit" | "other";
  amountCents: number;
  reference?: string | null;
}

export interface CreateSaleInput {
  organizationId: string;
  items: SaleItemInput[];
  payments: PaymentInput[];
  totalCents: number;
  taxCents?: number;
  discountCents?: number;
  customerId?: string | null;
  cardId?: string | null;
  branchId?: string | null;
  currency?: "CRC" | "USD";
  notes?: string | null;
  externalFolio?: string | null;
  idempotencyKey?: string | null;
  emitInvoice?: boolean;
}

export type CreateSaleResult =
  | {
      ok: true;
      saleId: string;
      invoiceId: string | null;
      folio: string | null;
      idempotent: boolean;
    }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "invalid"
        | "total_mismatch"
        | "payments_mismatch"
        | "not_found"
        | "error";
    };

export type VoidResult =
  | { ok: true; invoiceId: string | null; reversedLoyalty: number }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "reason_required"
        | "already_voided"
        | "not_found"
        | "error";
    };

function mapSaleError(message: string): CreateSaleResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/total_mismatch/.test(message))
    return { ok: false, reason: "total_mismatch" };
  if (/payments_total_mismatch/.test(message))
    return { ok: false, reason: "payments_mismatch" };
  if (/not_found/.test(message))
    return { ok: false, reason: "not_found" };
  if (/mismatch|invalid|required/.test(message))
    return { ok: false, reason: "invalid" };
  return { ok: false, reason: "error" };
}

function mapVoidError(message: string): VoidResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/reason_required/.test(message))
    return { ok: false, reason: "reason_required" };
  if (/already_voided/.test(message))
    return { ok: false, reason: "already_voided" };
  if (/not_found/.test(message))
    return { ok: false, reason: "not_found" };
  return { ok: false, reason: "error" };
}

function revalidate(saleId?: string, cardId?: string | null): void {
  revalidatePath("/dashboard/sales");
  revalidatePath("/dashboard/audit");
  revalidatePath("/dashboard/cards");
  if (saleId) revalidatePath(`/dashboard/sales/${saleId}`);
  if (cardId) revalidatePath(`/dashboard/cards/${cardId}`);
}

/** Register a sale (with items + payments) and optionally emit an invoice. */
export async function createSaleAction(
  input: CreateSaleInput,
): Promise<CreateSaleResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };

  const items = input.items.map((i) => ({
    name: i.name,
    product_ref: i.productRef ?? null,
    quantity: i.quantity,
    unit_price_cents: i.unitPriceCents,
    tax_rate_bps: i.taxRateBps ?? 0,
  }));
  const payments = input.payments.map((p) => ({
    method: p.method,
    amount_cents: p.amountCents,
    reference: p.reference ?? null,
  }));

  const supabase = await createClient();
  const { data, error } = await supabase.rpc("sale_create", {
    p_organization_id: input.organizationId,
    p_items: items,
    p_payments: payments,
    p_total_cents: input.totalCents,
    p_tax_cents: input.taxCents ?? 0,
    p_discount_cents: input.discountCents ?? 0,
    p_customer_id: input.customerId ?? null,
    p_card_id: input.cardId ?? null,
    p_branch_id: input.branchId ?? null,
    p_currency: input.currency ?? "CRC",
    p_notes: input.notes ?? null,
    p_external_folio: input.externalFolio ?? null,
    p_idempotency_key: input.idempotencyKey ?? null,
    p_emit_invoice: input.emitInvoice ?? true,
  });

  if (error) return mapSaleError(error.message);
  if (typeof data !== "object" || data === null || !("sale_id" in data)) {
    return { ok: false, reason: "error" };
  }
  const row = data as {
    sale_id: string;
    invoice_id?: string | null;
    folio?: string | null;
    idempotent?: boolean;
  };
  revalidate(row.sale_id, input.cardId ?? null);
  return {
    ok: true,
    saleId: row.sale_id,
    invoiceId: row.invoice_id ?? null,
    folio: row.folio ?? null,
    idempotent: Boolean(row.idempotent),
  };
}

/** Void a sale + its invoice, revert card projections and loyalty events. */
export async function voidSaleAction(
  saleId: string,
  reason: string,
): Promise<VoidResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  if (!reason.trim()) return { ok: false, reason: "reason_required" };
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("sale_void", {
    p_sale_id: saleId,
    p_reason: reason,
  });
  if (error) return mapVoidError(error.message);
  if (typeof data !== "object" || data === null) {
    return { ok: false, reason: "error" };
  }
  const row = data as { invoice_id?: string | null; reversed_loyalty?: number };
  revalidate(saleId);
  return {
    ok: true,
    invoiceId: row.invoice_id ?? null,
    reversedLoyalty: row.reversed_loyalty ?? 0,
  };
}
