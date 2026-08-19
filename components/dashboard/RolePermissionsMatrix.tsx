"use client";

import { useMemo, useState, useTransition } from "react";
import { setRolePermissionAction } from "@/actions/permissions";
import type { Permission } from "@/lib/permissions/roles";

interface PermissionRow {
  slug: string;
  description: string;
}

interface Assignment {
  role: string;
  permission: string;
}

interface Props {
  organizationId: string;
  readOnly: boolean;
  roles: readonly string[];
  permissions: readonly PermissionRow[];
  assignments: readonly Assignment[];
}

export function RolePermissionsMatrix({
  organizationId,
  readOnly,
  roles,
  permissions,
  assignments,
}: Props) {
  const [state, setState] = useState<Set<string>>(
    () => new Set(assignments.map((a) => `${a.role}::${a.permission}`)),
  );
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  const has = useMemo(
    () => (role: string, perm: string) => state.has(`${role}::${perm}`),
    [state],
  );

  function toggle(role: string, perm: string) {
    if (readOnly || isPending) return;
    const key = `${role}::${perm}`;
    const nextGranted = !state.has(key);

    // Optimistic update
    setState((prev) => {
      const next = new Set(prev);
      if (nextGranted) next.add(key);
      else next.delete(key);
      return next;
    });
    setError(null);

    startTransition(async () => {
      const result = await setRolePermissionAction(
        organizationId,
        role,
        perm as Permission,
        nextGranted,
      );
      if (!result.ok) {
        // Rollback
        setState((prev) => {
          const next = new Set(prev);
          if (nextGranted) next.delete(key);
          else next.add(key);
          return next;
        });
        setError(
          result.reason === "not_authorized"
            ? "No tienes permiso para editar la matriz."
            : "No se pudo aplicar el cambio. Intenta de nuevo.",
        );
      }
    });
  }

  return (
    <div className="space-y-3">
      {error && (
        <p
          role="alert"
          className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive"
        >
          {error}
        </p>
      )}

      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left text-muted-foreground">
            <tr>
              <th className="px-3 py-2.5 font-medium">Permiso</th>
              {roles.map((role) => (
                <th
                  key={role}
                  className="px-3 py-2.5 text-center font-medium capitalize"
                >
                  {role}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {permissions.map((perm) => (
              <tr key={perm.slug} className="hover:bg-muted/30">
                <td className="px-3 py-2">
                  <code className="text-xs">{perm.slug}</code>
                  <p className="text-xs text-muted-foreground">
                    {perm.description}
                  </p>
                </td>
                {roles.map((role) => (
                  <td key={role} className="px-3 py-2 text-center">
                    <input
                      type="checkbox"
                      className="h-4 w-4"
                      aria-label={`${role} · ${perm.slug}`}
                      checked={has(role, perm.slug)}
                      disabled={readOnly || isPending}
                      onChange={() => toggle(role, perm.slug)}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
