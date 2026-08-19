import type { Metadata } from "next";
import { getActiveMembership } from "@/lib/supabase/auth";
import { createClient } from "@/lib/supabase/server";
import { hasPermission } from "@/lib/permissions/has-permission";

export const metadata: Metadata = { title: "Beneficios" };
export const dynamic = "force-dynamic";

const RULE_TYPE_LABEL: Record<string, string> = {
  points_per_amount: "Puntos por monto",
  visits_per_reward: "Visitas por recompensa",
  tier: "Niveles / tiers",
  product_bonus: "Bono por producto",
  birthday_bonus: "Bono de cumpleaños",
};

const STATUS_LABEL: Record<string, string> = {
  draft: "Borrador",
  active: "Activa",
  inactive: "Inactiva",
};

const STATUS_CLASS: Record<string, string> = {
  active: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  draft: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
  inactive: "bg-muted text-muted-foreground",
};

interface RuleRow {
  id: string;
  name: string;
  description: string | null;
  rule_type: string;
  status: string;
  priority: number;
  params: Record<string, unknown>;
  starts_at: string | null;
  ends_at: string | null;
}

function summarizeParams(row: RuleRow): string {
  const p = row.params ?? {};
  switch (row.rule_type) {
    case "points_per_amount": {
      const per = Number(p.amount_cents_per_point ?? 100000);
      return `1 punto por cada ₡${Math.round(per / 100).toLocaleString("es-CR")}`;
    }
    case "visits_per_reward": {
      const req = Number(p.visits_required ?? 9);
      const qty = Number(p.reward_quantity ?? 1);
      return `${req} visitas → ${qty} recompensa(s)`;
    }
    case "product_bonus": {
      const refs = Array.isArray(p.product_refs) ? p.product_refs : [];
      const bonus = Number(p.bonus_points ?? 0);
      return `+${bonus} puntos por ítem (${refs.length} SKU)`;
    }
    case "birthday_bonus": {
      const bonus = Number(p.bonus_points ?? 0);
      return `+${bonus} puntos el día de cumpleaños`;
    }
    case "tier": {
      const tiers = Array.isArray(p.thresholds) ? p.thresholds.length : 0;
      return `${tiers} nivel(es) definido(s)`;
    }
    default:
      return "";
  }
}

export default async function BenefitsPage() {
  const membership = await getActiveMembership();
  if (!membership) return null;

  const canManage = await hasPermission(
    membership.organizationId,
    "program.manage",
  );

  const supabase = await createClient();
  const { data } = await supabase
    .from("benefit_rules")
    .select(
      "id, name, description, rule_type, status, priority, params, starts_at, ends_at",
    )
    .eq("organization_id", membership.organizationId)
    .order("priority", { ascending: true });

  const rules = (data ?? []) as unknown as RuleRow[];

  return (
    <main className="mx-auto max-w-5xl px-4 py-8">
      <h1 className="mb-1 text-2xl font-bold">Beneficios</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Reglas configurables del programa. Cada venta activa las reglas
        vigentes y agrega eventos al historial del cliente.
      </p>

      {!canManage && (
        <p className="mb-4 rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">
          Solo un usuario con <code>program.manage</code> puede editar reglas.
          Aquí solo se muestran las existentes.
        </p>
      )}

      {rules.length === 0 ? (
        <div className="rounded-lg border bg-muted/30 px-6 py-10 text-center text-sm text-muted-foreground">
          Aún no hay reglas de beneficios configuradas.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-muted-foreground">
              <tr>
                <th className="px-4 py-2.5 font-medium">Nombre</th>
                <th className="px-4 py-2.5 font-medium">Tipo</th>
                <th className="px-4 py-2.5 font-medium">Parámetros</th>
                <th className="px-4 py-2.5 font-medium">Prio.</th>
                <th className="px-4 py-2.5 font-medium">Vigencia</th>
                <th className="px-4 py-2.5 font-medium">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rules.map((row) => (
                <tr key={row.id} className="hover:bg-muted/30">
                  <td className="px-4 py-2.5">
                    <p className="font-medium">{row.name}</p>
                    {row.description && (
                      <p className="text-xs text-muted-foreground">
                        {row.description}
                      </p>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-muted-foreground">
                    {RULE_TYPE_LABEL[row.rule_type] ?? row.rule_type}
                  </td>
                  <td className="px-4 py-2.5 text-muted-foreground">
                    {summarizeParams(row)}
                  </td>
                  <td className="px-4 py-2.5 tabular-nums">{row.priority}</td>
                  <td className="px-4 py-2.5 text-xs text-muted-foreground">
                    {row.starts_at || row.ends_at ? (
                      <>
                        {row.starts_at
                          ? new Date(row.starts_at).toLocaleDateString("es-CR")
                          : "—"}{" "}
                        →{" "}
                        {row.ends_at
                          ? new Date(row.ends_at).toLocaleDateString("es-CR")
                          : "—"}
                      </>
                    ) : (
                      "Indefinida"
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={`inline-block rounded-full px-2.5 py-1 text-xs font-medium ${STATUS_CLASS[row.status] ?? ""}`}
                    >
                      {STATUS_LABEL[row.status] ?? row.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <details className="mt-6 rounded-lg border p-4 text-sm">
        <summary className="cursor-pointer font-medium">
          Cómo funciona
        </summary>
        <ul className="mt-3 space-y-1.5 text-muted-foreground">
          <li>
            <strong>Puntos por monto</strong> — <code>amount_cents_per_point</code>.
            Ejemplo: 100000 = 1 punto por ₡1,000.
          </li>
          <li>
            <strong>Visitas por recompensa</strong> —{" "}
            <code>visits_required</code>, <code>reward_quantity</code>. Con{" "}
            <code>include_all=false</code> se limita a productos en{" "}
            <code>product_refs</code>.
          </li>
          <li>
            <strong>Bono por producto</strong> — <code>product_refs</code> +{" "}
            <code>bonus_points</code>.
          </li>
          <li>
            <strong>Bono de cumpleaños</strong> — <code>bonus_points</code>.
            Aplica solo si <code>customers.birthdate</code> coincide con la
            fecha de la venta.
          </li>
          <li>
            <strong>Tier</strong> — <code>thresholds</code> como arreglo{" "}
            <code>[{`{ tier, min_spent_cents }`}]</code> ordenado ascendente.
          </li>
        </ul>
      </details>
    </main>
  );
}
