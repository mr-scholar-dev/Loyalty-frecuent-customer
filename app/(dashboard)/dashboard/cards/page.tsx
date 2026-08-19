import type { Metadata } from "next";
import { CreditCard } from "lucide-react";
import { getActiveMembership } from "@/lib/supabase/auth";
import { createClient } from "@/lib/supabase/server";
import { EmptyState } from "@/components/dashboard/EmptyState";

export const metadata: Metadata = { title: "Tarjetas" };
export const dynamic = "force-dynamic";

interface CardRow {
  id: string;
  card_number: string;
  status: string;
  tier: string | null;
  purchases_count: number;
  lifetime_spent_cents: number;
  last_used_at: string | null;
  customer: { full_name: string; phone_normalized: string } | null;
  vehicle: { license_plate_normalized: string } | null;
}

function statusLabel(status: string): string {
  switch (status) {
    case "active":
      return "Activa";
    case "inactive":
      return "Inactiva";
    case "suspended":
      return "Suspendida";
    case "cancelled":
      return "Cancelada";
    case "expired":
      return "Vencida";
    default:
      return status;
  }
}

function statusClass(status: string): string {
  switch (status) {
    case "active":
      return "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400";
    case "suspended":
      return "bg-amber-500/10 text-amber-600 dark:text-amber-400";
    case "cancelled":
    case "expired":
      return "bg-destructive/10 text-destructive";
    default:
      return "bg-muted text-muted-foreground";
  }
}

function formatColones(cents: number): string {
  const colones = Math.round(cents / 100);
  return new Intl.NumberFormat("es-CR", {
    style: "currency",
    currency: "CRC",
    maximumFractionDigits: 0,
  }).format(colones);
}

export default async function CardsPage() {
  const membership = await getActiveMembership();
  if (!membership) return null;

  const supabase = await createClient();
  const { data } = await supabase
    .from("cards")
    .select(
      `
      id, card_number, status, tier, purchases_count, lifetime_spent_cents, last_used_at,
      customer:customers ( full_name, phone_normalized ),
      vehicle:vehicles ( license_plate_normalized )
      `,
    )
    .eq("organization_id", membership.organizationId)
    .order("created_at", { ascending: false })
    .limit(200);

  const rows = (data ?? []) as unknown as CardRow[];

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="mb-1 text-2xl font-bold">Tarjetas</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Listado de tarjetas de cliente frecuente. Un cliente puede tener varias
        tarjetas.
      </p>

      {rows.length === 0 ? (
        <EmptyState
          icon={CreditCard}
          title="Sin tarjetas todavía"
          description="Cuando registres tu primer cliente aparecerá aquí su tarjeta."
          action={{ label: "Ir a Clientes", href: "/dashboard/customers" }}
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-muted-foreground">
              <tr>
                <th className="px-4 py-2.5 font-medium">Tarjeta</th>
                <th className="px-4 py-2.5 font-medium">Cliente</th>
                <th className="px-4 py-2.5 font-medium">Placa</th>
                <th className="px-4 py-2.5 font-medium">Compras</th>
                <th className="px-4 py-2.5 font-medium">Total</th>
                <th className="px-4 py-2.5 font-medium">Última</th>
                <th className="px-4 py-2.5 font-medium">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((row) => (
                <tr key={row.id} className="hover:bg-muted/30">
                  <td className="px-4 py-2.5 font-mono text-xs">
                    {row.card_number}
                    {row.tier && (
                      <span className="ml-2 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-primary">
                        {row.tier}
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <span className="font-medium">
                      {row.customer?.full_name ?? "—"}
                    </span>
                    {row.customer?.phone_normalized && (
                      <p className="text-xs text-muted-foreground">
                        {row.customer.phone_normalized}
                      </p>
                    )}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-xs">
                    {row.vehicle?.license_plate_normalized ?? "—"}
                  </td>
                  <td className="px-4 py-2.5 tabular-nums">
                    {row.purchases_count}
                  </td>
                  <td className="px-4 py-2.5 tabular-nums">
                    {formatColones(row.lifetime_spent_cents)}
                  </td>
                  <td className="px-4 py-2.5 text-xs text-muted-foreground">
                    {row.last_used_at
                      ? new Date(row.last_used_at).toLocaleDateString("es-CR")
                      : "—"}
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={`inline-block rounded-full px-2.5 py-1 text-xs font-medium ${statusClass(row.status)}`}
                    >
                      {statusLabel(row.status)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
