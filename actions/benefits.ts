"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { hasPaidAccess } from "@/lib/supabase/auth";

export type BenefitRuleType =
  | "points_per_amount"
  | "visits_per_reward"
  | "tier"
  | "product_bonus"
  | "birthday_bonus";

export type BenefitRuleStatus = "draft" | "active" | "inactive";

export interface UpsertRuleInput {
  organizationId: string;
  id?: string | null;
  name: string;
  description?: string | null;
  ruleType: BenefitRuleType;
  params: Record<string, unknown>;
  priority?: number;
  status?: BenefitRuleStatus;
  startsAt?: string | null;
  endsAt?: string | null;
}

export type MutationResult =
  | { ok: true; id: string }
  | { ok: false; reason: "not_authorized" | "invalid" | "not_found" | "error" };

function mapError(message: string): MutationResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/not_found/.test(message))
    return { ok: false, reason: "not_found" };
  if (/invalid|check/i.test(message))
    return { ok: false, reason: "invalid" };
  return { ok: false, reason: "error" };
}

/** Create or update a benefit rule (via SECURITY DEFINER RPC). */
export async function upsertBenefitRuleAction(
  input: UpsertRuleInput,
): Promise<MutationResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("benefit_rule_upsert", {
    p_organization_id: input.organizationId,
    p_id: input.id ?? null,
    p_name: input.name,
    p_description: input.description ?? null,
    p_rule_type: input.ruleType,
    p_params: input.params,
    p_priority: input.priority ?? 100,
    p_status: input.status ?? "draft",
    p_starts_at: input.startsAt ?? null,
    p_ends_at: input.endsAt ?? null,
  });
  if (error) return mapError(error.message);
  const row = data as { id: string } | null;
  if (!row) return { ok: false, reason: "error" };
  revalidatePath("/dashboard/benefits");
  revalidatePath("/dashboard/reports");
  return { ok: true, id: row.id };
}

export interface UpsertRewardInput {
  organizationId: string;
  id?: string | null;
  name: string;
  description?: string | null;
  costPoints: number;
  stock?: number | null;
  active?: boolean;
}

/** Create or update a reward catalog entry. */
export async function upsertRewardAction(
  input: UpsertRewardInput,
): Promise<MutationResult> {
  if (!(await hasPaidAccess())) return { ok: false, reason: "not_authorized" };
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("reward_catalog_upsert", {
    p_organization_id: input.organizationId,
    p_id: input.id ?? null,
    p_name: input.name,
    p_description: input.description ?? null,
    p_cost_points: input.costPoints,
    p_stock: input.stock ?? null,
    p_active: input.active ?? true,
  });
  if (error) return mapError(error.message);
  const row = data as { id: string } | null;
  if (!row) return { ok: false, reason: "error" };
  revalidatePath("/dashboard/rewards");
  return { ok: true, id: row.id };
}
