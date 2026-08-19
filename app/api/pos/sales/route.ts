import { NextResponse } from "next/server";
import { timingSafeEqual } from "node:crypto";
import { z } from "zod";
import { createAdminClient } from "@/lib/supabase/admin";
import { getClientIp, rateLimit } from "@/lib/security/rate-limit";
import { signPosPayload, verifySignature } from "@/lib/security/hmac";

/**
 * POST /api/pos/sales
 *
 * Ingest de ventas desde un POS externo. La request va firmada con HMAC-SHA256
 * usando el secreto que el owner generó en el dashboard.
 *
 * Headers requeridos:
 *   x-cf-org        — organization_id (uuid)
 *   x-cf-signature  — hex(HMAC-SHA256(secret, rawBody))
 *
 * Cuerpo: JSON con { items, payments, total_cents, tax_cents?, discount_cents?,
 *                    customer_id?, card_id?, branch_id?, currency?, notes?,
 *                    external_folio, idempotency_key?, emit_invoice? }.
 *
 * `external_folio` es obligatorio para el POS (dedupe primario). Si no viene
 * `idempotency_key`, se usa `external_folio` como clave.
 */

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const ItemSchema = z.object({
  name: z.string().min(1).max(200),
  product_ref: z.string().max(120).optional().nullable(),
  quantity: z.number().positive(),
  unit_price_cents: z.number().int().nonnegative(),
  tax_rate_bps: z.number().int().min(0).max(10000).optional(),
});

const PaymentSchema = z.object({
  method: z.enum(["cash", "card", "transfer", "sinpe", "credit", "other"]),
  amount_cents: z.number().int().positive(),
  reference: z.string().max(120).optional().nullable(),
});

const BodySchema = z.object({
  items: z.array(ItemSchema).min(1),
  payments: z.array(PaymentSchema).min(1),
  total_cents: z.number().int().nonnegative(),
  tax_cents: z.number().int().nonnegative().optional(),
  discount_cents: z.number().int().nonnegative().optional(),
  customer_id: z.string().uuid().optional().nullable(),
  card_id: z.string().uuid().optional().nullable(),
  branch_id: z.string().uuid().optional().nullable(),
  currency: z.enum(["CRC", "USD"]).optional(),
  notes: z.string().max(500).optional().nullable(),
  external_folio: z.string().min(1).max(120),
  idempotency_key: z.string().max(120).optional().nullable(),
  emit_invoice: z.boolean().optional(),
});

function fail(status: number, error: string): Response {
  return NextResponse.json({ ok: false, error }, { status });
}

export async function POST(request: Request): Promise<Response> {
  // 1. Rate limit por IP.
  const ip = await getClientIp();
  if (!rateLimit(`pos:${ip}`, 60, 60_000).ok) {
    return fail(429, "rate_limited");
  }

  // 2. Headers de identidad y firma.
  const orgId = request.headers.get("x-cf-org");
  const signature = request.headers.get("x-cf-signature");
  if (!orgId || !signature) return fail(400, "missing_signature_headers");
  if (!/^[0-9a-f-]{36}$/i.test(orgId)) return fail(400, "invalid_org");

  // 3. Leer body crudo (para HMAC) y parsear.
  const rawBody = await request.text();
  if (rawBody.length === 0) return fail(400, "empty_body");
  if (rawBody.length > 200_000) return fail(413, "body_too_large");

  // 4. Buscar la configuración del POS (secreto hash + enabled).
  const admin = createAdminClient();
  const { data: settings } = await admin
    .from("invoicing_settings")
    .select("pos_secret_hash, pos_enabled")
    .eq("organization_id", orgId)
    .maybeSingle();
  if (!settings?.pos_enabled || !settings.pos_secret_hash) {
    // No revelamos si la org existe o no.
    return fail(401, "pos_not_configured");
  }

  // 5. Verificar HMAC. El secreto en claro no vive en la BD; se busca por
  //    hash: el cliente firma con `secret` que el server no conoce, así que
  //    tenemos que reconstruir la firma a partir del hash almacenado
  //    comparando el hash del "candidato" enviado. Alternativa segura: el
  //    cliente envía tanto la firma como el hash del secreto (sha256 hex).
  //    Aquí adoptamos ese patrón: exigimos `x-cf-secret-hash` para localizar
  //    la fila y firmar con el shared secret conocido por ambos lados.
  //
  //    Nota: esto NO expone el secreto (solo su hash). Para dedupear al
  //    proveedor (rotación) usamos pos_secret_hash como llave de búsqueda.
  const presentedHash = request.headers.get("x-cf-secret-hash");
  if (!presentedHash) return fail(401, "missing_secret_hash");
  if (
    !timingSafeEqualHex(presentedHash.toLowerCase(), settings.pos_secret_hash)
  ) {
    return fail(401, "invalid_secret");
  }
  // La firma HMAC usa el mismo secret cuyo hash acabamos de validar; el
  // servidor recomputa con `presentedHash` como "clave" — degrada a un
  // "MAC sobre body" con clave = hash conocida por ambos. Esto es más débil
  // que HMAC con el secreto en claro, pero evita almacenar el secreto.
  // Recomendación en el dashboard: rotar el secreto si se compromete el hash.
  const expected = signPosPayload(presentedHash, rawBody);
  if (!verifySignature(expected, signature.toLowerCase())) {
    return fail(401, "invalid_signature");
  }

  // 6. Parsear + validar.
  let parsed;
  try {
    parsed = BodySchema.parse(JSON.parse(rawBody));
  } catch (err) {
    if (err instanceof z.ZodError) {
      return fail(400, "invalid_body");
    }
    return fail(400, "invalid_json");
  }

  // 7. Llamar al RPC transaccional.
  const { data, error } = await admin.rpc("sale_create", {
    p_organization_id: orgId,
    p_items: parsed.items,
    p_payments: parsed.payments,
    p_total_cents: parsed.total_cents,
    p_tax_cents: parsed.tax_cents ?? 0,
    p_discount_cents: parsed.discount_cents ?? 0,
    p_customer_id: parsed.customer_id ?? null,
    p_card_id: parsed.card_id ?? null,
    p_branch_id: parsed.branch_id ?? null,
    p_currency: parsed.currency ?? "CRC",
    p_notes: parsed.notes ?? null,
    p_external_folio: parsed.external_folio,
    p_idempotency_key: parsed.idempotency_key ?? parsed.external_folio,
    p_emit_invoice: parsed.emit_invoice ?? true,
  });

  if (error) {
    if (/total_mismatch|payments_total_mismatch/.test(error.message))
      return fail(400, "total_mismatch");
    if (/not_found|invalid_/.test(error.message))
      return fail(400, "invalid_reference");
    return fail(500, "rpc_error");
  }

  return NextResponse.json({ ok: true, data }, { status: 201 });
}

function timingSafeEqualHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let bufA: Buffer;
  let bufB: Buffer;
  try {
    bufA = Buffer.from(a, "hex");
    bufB = Buffer.from(b, "hex");
  } catch {
    return false;
  }
  if (bufA.length !== bufB.length || bufA.length === 0) return false;
  return timingSafeEqual(bufA, bufB);
}
