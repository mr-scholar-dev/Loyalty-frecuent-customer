import "server-only";

/**
 * Cliente Frecuente 2.0 · Fase 3 · Abstracción de proveedores de facturación.
 *
 * El objetivo es que cambiar de proveedor (interno, Alegra, integración
 * directa con Hacienda CR) sea un cambio de configuración por organización,
 * no un refactor. Cada proveedor implementa `InvoicingProvider`.
 *
 * Estado actual:
 *   - `internal`  — factura interna con folio propio. Ya implementada por
 *     el RPC `invoice_emit` (provider='internal'). Este archivo la expone
 *     por completitud.
 *   - `hacienda_cr` — STUB. Deja la factura en `signature_state='queued'`
 *     y devuelve inmediatamente. Un worker externo (edge function o cron)
 *     debe procesar la cola llamando a `invoice_signature_advance` con el
 *     resultado del proveedor real (Alegra / Facturactiva / API Hacienda).
 *     La decisión del proveedor comercial queda pendiente.
 *   - `external` — el POS externo ya emitió la factura; aquí solo se
 *     registra `provider_reference` y no se firma.
 */

import { createClient } from "@/lib/supabase/server";
import { createAdminClient } from "@/lib/supabase/admin";

export type InvoiceProvider = "internal" | "hacienda_cr" | "external";

export interface EmitOptions {
  saleId: string;
  externalId?: string | null;
}

export type EmitResult =
  | {
      ok: true;
      invoiceId: string;
      folio: string;
      signatureState: "not_required" | "queued" | "signed";
    }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "sale_voided"
        | "invoice_exists"
        | "not_found"
        | "provider_not_configured"
        | "error";
      message?: string;
    };

export interface InvoicingProvider {
  readonly kind: InvoiceProvider;
  emit(options: EmitOptions): Promise<EmitResult>;
}

// ---- Internal provider ------------------------------------------------------
const internalProvider: InvoicingProvider = {
  kind: "internal",
  async emit({ saleId, externalId }) {
    const supabase = await createClient();
    const { data, error } = await supabase.rpc("invoice_emit", {
      p_sale_id: saleId,
      p_provider: "internal",
      p_external_id: externalId ?? null,
    });
    if (error) return mapEmitError(error.message);
    const row = data as { invoice_id: string; folio: string } | null;
    if (!row) return { ok: false, reason: "error" };
    return {
      ok: true,
      invoiceId: row.invoice_id,
      folio: row.folio,
      signatureState: "not_required",
    };
  },
};

// ---- External provider (POS externo ya facturó) ----------------------------
const externalProvider: InvoicingProvider = {
  kind: "external",
  async emit({ saleId, externalId }) {
    const supabase = await createClient();
    const { data, error } = await supabase.rpc("invoice_emit", {
      p_sale_id: saleId,
      p_provider: "external",
      p_external_id: externalId ?? null,
    });
    if (error) return mapEmitError(error.message);
    const row = data as { invoice_id: string; folio: string } | null;
    if (!row) return { ok: false, reason: "error" };
    return {
      ok: true,
      invoiceId: row.invoice_id,
      folio: row.folio,
      signatureState: "not_required",
    };
  },
};

// ---- Hacienda CR provider (STUB — encola para el worker) -------------------
const haciendaCrProvider: InvoicingProvider = {
  kind: "hacienda_cr",
  async emit({ saleId, externalId }) {
    // 1. Emitir la factura con el proveedor marcado como hacienda_cr.
    //    signature_state pasa a 'queued' abajo con el admin client, ya que la
    //    default del RPC es 'not_required'.
    const supabase = await createClient();
    const { data, error } = await supabase.rpc("invoice_emit", {
      p_sale_id: saleId,
      p_provider: "hacienda_cr",
      p_external_id: externalId ?? null,
    });
    if (error) return mapEmitError(error.message);
    const row = data as { invoice_id: string; folio: string } | null;
    if (!row) return { ok: false, reason: "error" };

    // 2. Marcarla como queued para que el worker externo la tome. Se usa el
    //    admin client porque `invoice_signature_advance` solo la puede llamar
    //    el service role.
    const admin = createAdminClient();
    await admin
      .from("invoices")
      .update({ signature_state: "queued" })
      .eq("id", row.invoice_id);
    await admin.from("invoice_events").insert({
      invoice_id: row.invoice_id,
      organization_id: (
        await admin
          .from("sales")
          .select("organization_id")
          .eq("id", saleId)
          .single()
      ).data?.organization_id,
      event: "signature.queued",
    });

    return {
      ok: true,
      invoiceId: row.invoice_id,
      folio: row.folio,
      signatureState: "queued",
    };
  },
};

// ---- Registro y selector ---------------------------------------------------
const PROVIDERS: Record<InvoiceProvider, InvoicingProvider> = {
  internal: internalProvider,
  external: externalProvider,
  hacienda_cr: haciendaCrProvider,
};

/** Resolve the configured provider for an organization (default internal). */
export async function getInvoicingProvider(
  organizationId: string,
): Promise<InvoicingProvider> {
  const admin = createAdminClient();
  const { data } = await admin
    .from("invoicing_settings")
    .select("provider")
    .eq("organization_id", organizationId)
    .maybeSingle();
  const kind = (data?.provider ?? "internal") as InvoiceProvider;
  return PROVIDERS[kind] ?? PROVIDERS.internal;
}

/** Emit an invoice using the organization's configured provider. */
export async function emitInvoiceForOrg(
  organizationId: string,
  options: EmitOptions,
): Promise<EmitResult> {
  const provider = await getInvoicingProvider(organizationId);
  return provider.emit(options);
}

function mapEmitError(message: string): EmitResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/sale_voided/.test(message))
    return { ok: false, reason: "sale_voided" };
  if (/invoice_exists/.test(message))
    return { ok: false, reason: "invoice_exists" };
  if (/sale_not_found|not_found/.test(message))
    return { ok: false, reason: "not_found" };
  return { ok: false, reason: "error", message };
}
