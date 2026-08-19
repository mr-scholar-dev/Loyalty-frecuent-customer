"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { hasPaidAccess } from "@/lib/supabase/auth";
import { issuePublicToken } from "@/lib/security/token";

/**
 * Cliente Frecuente 2.0 · server actions para la tabla `cards`.
 *
 * Todas las mutaciones pasan por RPCs SECURITY DEFINER (`card_create`,
 * `card_set_status`, `card_reissue`) que verifican el permiso correcto y
 * escriben la auditoría en la misma transacción. Bajo la sesión del usuario,
 * `auth.uid()` en el RPC = el usuario que actúa.
 */

export type CardActionResult =
  | { ok: true }
  | {
      ok: false;
      reason:
        | "not_authorized"
        | "reason_required"
        | "invalid_state"
        | "not_found"
        | "error";
    };

export type CardCreateResult =
  | { ok: true; cardId: string; cardNumber: string; token: string }
  | { ok: false; reason: "not_authorized" | "invalid" | "error" };

export type CardReissueResult =
  | { ok: true; newToken: string }
  | { ok: false; reason: "not_authorized" | "not_found" | "error" };

function revalidate(cardId?: string): void {
  revalidatePath("/dashboard/cards");
  if (cardId) revalidatePath(`/dashboard/cards/${cardId}`);
  revalidatePath("/dashboard/audit");
}

function mapMessage(message: string): CardActionResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/reason_required/.test(message))
    return { ok: false, reason: "reason_required" };
  if (/card_not_found|not_found/.test(message))
    return { ok: false, reason: "not_found" };
  if (/invalid_/.test(message))
    return { ok: false, reason: "invalid_state" };
  return { ok: false, reason: "error" };
}

export interface CardCreateInput {
  organizationId: string;
  customerId: string;
  vehicleId?: string | null;
  branchId?: string | null;
  membershipId?: string | null;
  tier?: string | null;
  expiresAt?: string | null;
}

/** Create a new card, mint a public token and store its hash+prefix. */
export async function createCardAction(
  input: CardCreateInput,
): Promise<CardCreateResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };

  const issued = issuePublicToken();
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("card_create", {
    p_organization_id: input.organizationId,
    p_customer_id: input.customerId,
    p_public_token_hash: issued.hash,
    p_public_token_prefix: issued.prefix,
    p_vehicle_id: input.vehicleId ?? null,
    p_branch_id: input.branchId ?? null,
    p_tier: input.tier ?? null,
    p_expires_at: input.expiresAt ?? null,
    p_membership_id: input.membershipId ?? null,
  });

  if (error) {
    if (/not_authorized|permission|denied/i.test(error.message))
      return { ok: false, reason: "not_authorized" };
    if (/invalid_|not_found|mismatch/.test(error.message))
      return { ok: false, reason: "invalid" };
    return { ok: false, reason: "error" };
  }

  if (
    typeof data !== "object" ||
    data === null ||
    !("card_id" in data) ||
    !("card_number" in data)
  ) {
    return { ok: false, reason: "error" };
  }
  const row = data as { card_id: string; card_number: string };
  revalidate(row.card_id);
  return {
    ok: true,
    cardId: row.card_id,
    cardNumber: row.card_number,
    token: issued.token,
  };
}

/** Change a card's status (activate/inactive/suspended/cancelled/expired). */
export async function setCardStatusAction(
  cardId: string,
  status: "active" | "inactive" | "suspended" | "cancelled" | "expired",
  reason: string | null,
): Promise<CardActionResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  const trimmed = reason?.trim() ?? "";
  if (status !== "active" && trimmed.length === 0) {
    return { ok: false, reason: "reason_required" };
  }
  const supabase = await createClient();
  const { error } = await supabase.rpc("card_set_status", {
    p_card_id: cardId,
    p_status: status,
    p_reason: trimmed || null,
  });
  if (error) return mapMessage(error.message);
  revalidate(cardId);
  return { ok: true };
}

/** Reissue a card token (revokes the previous one). */
export async function reissueCardAction(
  cardId: string,
  reason: string | null,
): Promise<CardReissueResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  const issued = issuePublicToken();
  const supabase = await createClient();
  const { error } = await supabase.rpc("card_reissue", {
    p_card_id: cardId,
    p_new_hash: issued.hash,
    p_new_prefix: issued.prefix,
    p_reason: reason?.trim() || null,
  });
  if (error) {
    if (/not_authorized|permission|denied/i.test(error.message))
      return { ok: false, reason: "not_authorized" };
    if (/card_not_found/.test(error.message))
      return { ok: false, reason: "not_found" };
    return { ok: false, reason: "error" };
  }
  revalidate(cardId);
  return { ok: true, newToken: issued.token };
}
