"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import type { Permission } from "@/lib/permissions/roles";
import { hasPermission } from "@/lib/permissions/has-permission";

export type PermissionMutationResult =
  | { ok: true }
  | { ok: false; reason: "not_authorized" | "invalid" | "error" };

function mapError(message: string): PermissionMutationResult {
  if (/not_authorized|permission|denied/i.test(message))
    return { ok: false, reason: "not_authorized" };
  if (/unknown_permission/.test(message))
    return { ok: false, reason: "invalid" };
  return { ok: false, reason: "error" };
}

/** Toggle a permission for a role template (organization-scoped audit). */
export async function setRolePermissionAction(
  organizationId: string,
  role: string,
  permission: Permission,
  granted: boolean,
): Promise<PermissionMutationResult> {
  const supabase = await createClient();
  const { error } = await supabase.rpc("role_permission_set", {
    p_organization_id: organizationId,
    p_role: role,
    p_permission: permission,
    p_granted: granted,
  });
  if (error) return mapError(error.message);
  revalidatePath("/dashboard/settings/roles");
  return { ok: true };
}

/**
 * Override a permission for a specific member. `clear = true` removes the
 * override entirely (member falls back to their role template).
 */
export async function setMemberPermissionAction(
  organizationMemberId: string,
  permission: Permission,
  granted: boolean,
  clear = false,
): Promise<PermissionMutationResult> {
  const supabase = await createClient();
  const { error } = await supabase.rpc("member_permission_set", {
    p_organization_member_id: organizationMemberId,
    p_permission: permission,
    p_granted: granted,
    p_clear: clear,
  });
  if (error) return mapError(error.message);
  revalidatePath("/dashboard/settings/roles");
  revalidatePath("/dashboard/team");
  return { ok: true };
}

/** Server helper to gate a Server Component render on a permission. */
export async function checkPermission(
  organizationId: string,
  permission: Permission,
): Promise<boolean> {
  return hasPermission(organizationId, permission);
}
