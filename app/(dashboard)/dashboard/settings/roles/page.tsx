import type { Metadata } from "next";
import { getActiveMembership } from "@/lib/supabase/auth";
import { hasPermission } from "@/lib/permissions/has-permission";
import { createClient } from "@/lib/supabase/server";
import { RolePermissionsMatrix } from "@/components/dashboard/RolePermissionsMatrix";

export const metadata: Metadata = { title: "Roles y permisos" };
export const dynamic = "force-dynamic";

const TEMPLATE_ROLES = [
  "owner",
  "admin",
  "manager",
  "cashier",
  "sales",
  "auditor",
  "support",
  "employee",
];

export default async function RolesSettingsPage() {
  const membership = await getActiveMembership();
  if (!membership) return null;

  const canManage = await hasPermission(
    membership.organizationId,
    "roles.manage",
  );

  const supabase = await createClient();
  const [{ data: perms }, { data: rolePerms }] = await Promise.all([
    supabase.from("permissions").select("slug, description").order("slug"),
    supabase.from("role_permissions").select("role, permission"),
  ]);

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="mb-1 text-2xl font-bold">Roles y permisos</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Plantillas de rol → permisos. Los cambios aplican a toda la
        organización. Owner y Admin siempre tienen acceso total.
      </p>

      {!canManage && (
        <p className="mb-4 rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">
          Solo un usuario con el permiso <code>roles.manage</code> puede editar
          esta matriz.
        </p>
      )}

      <RolePermissionsMatrix
        organizationId={membership.organizationId}
        readOnly={!canManage}
        roles={TEMPLATE_ROLES}
        permissions={perms ?? []}
        assignments={rolePerms ?? []}
      />
    </main>
  );
}
