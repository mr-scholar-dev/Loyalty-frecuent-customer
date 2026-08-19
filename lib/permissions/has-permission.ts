import "server-only";
import { createClient } from "@/lib/supabase/server";
import type { Permission } from "@/lib/permissions/roles";

/**
 * Server-side authoritative permission check. Delegates to the SQL helper
 * `public.has_permission(org, perm)` (SECURITY DEFINER), which combines the
 * role-template with `member_permissions` overrides.
 *
 * Fails closed: any error → false. Never leaks the reason.
 */
export async function hasPermission(
  organizationId: string,
  permission: Permission,
): Promise<boolean> {
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("has_permission", {
    p_org: organizationId,
    p_perm: permission,
  });
  if (error) return false;
  return Boolean(data);
}

/**
 * Batch check — resolves each permission in parallel. Useful for gating a page
 * that shows/hides multiple actions in one round.
 */
export async function permissionMap<K extends Permission>(
  organizationId: string,
  permissions: readonly K[],
): Promise<Record<K, boolean>> {
  const results = await Promise.all(
    permissions.map((p) => hasPermission(organizationId, p)),
  );
  const out = {} as Record<K, boolean>;
  permissions.forEach((p, i) => {
    out[p] = results[i]!;
  });
  return out;
}
