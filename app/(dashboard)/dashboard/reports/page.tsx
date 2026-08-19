import type { Metadata } from "next";
import { getActiveMembership } from "@/lib/supabase/auth";
import { createClient } from "@/lib/supabase/server";
import { hasPermission } from "@/lib/permissions/has-permission";

export const metadata: Metadata = { title: "Reportes" };
export const dynamic = "force-dynamic";

interface SaleRow {
  id: string;
  total_cents: number;
  status: string;
  created_at: string;
  card_id: string | null;
  customer_id: string | null;
}

function formatColones(cents: number): string {
  return new Intl.NumberFormat("es-CR", {
    style: "currency",
    currency: "CRC",
    maximumFractionDigits: 0,
  }).format(Math.round(cents / 100));
}

interface DailyBucket {
  date: string;
  total: number;
  count: number;
}

function bucketByDay(
  rows: readonly SaleRow[],
  days: number,
): DailyBucket[] {
  const today = new Date();
  const buckets: DailyBucket[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    const key = d.toISOString().slice(0, 10);
    buckets.push({ date: key, total: 0, count: 0 });
  }
  const map = new Map(buckets.map((b) => [b.date, b]));
  for (const row of rows) {
    if (row.status === "voided") continue;
    const key = row.created_at.slice(0, 10);
    const b = map.get(key);
    if (b) {
      b.total += row.total_cents;
      b.count += 1;
    }
  }
  return buckets;
}

export default async function ReportsPage() {
  const membership = await getActiveMembership();
  if (!membership) return null;
  const canView = await hasPermission(
    membership.organizationId,
    "reports.view",
  );
  if (!canView) {
    return (
      <main className="mx-auto max-w-4xl px-4 py-8">
        <h1 className="mb-1 text-2xl font-bold">Reportes</h1>
        <p className="rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">
          Tu rol no incluye <code>reports.view</code>.
        </p>
      </main>
    );
  }

  const supabase = await createClient();
  const since = new Date();
  since.setDate(since.getDate() - 30);

  const [{ data: sales }, { data: topCards }, { count: activeCards }] =
    await Promise.all([
      supabase
        .from("sales")
        .select("id, total_cents, status, created_at, card_id, customer_id")
        .eq("organization_id", membership.organizationId)
        .gte("created_at", since.toISOString())
        .order("created_at", { ascending: false })
        .limit(2000),
      supabase
        .from("cards")
        .select(
          "id, card_number, purchases_count, lifetime_spent_cents, customer:customers ( full_name )",
        )
        .eq("organization_id", membership.organizationId)
        .order("lifetime_spent_cents", { ascending: false })
        .limit(10),
      supabase
        .from("cards")
        .select("id", { count: "exact", head: true })
        .eq("organization_id", membership.organizationId)
        .eq("status", "active"),
    ]);

  const rows = (sales ?? []) as unknown as SaleRow[];
  const validSales = rows.filter((r) => r.status !== "voided");
  const totalCents = validSales.reduce((acc, r) => acc + r.total_cents, 0);
  const salesCount = validSales.length;
  const withCard = validSales.filter((r) => r.card_id !== null).length;
  const avgTicket =
    salesCount > 0 ? Math.round(totalCents / salesCount) : 0;
  const cfShare = salesCount > 0 ? Math.round((withCard / salesCount) * 100) : 0;
  const buckets = bucketByDay(rows, 14);
  const maxBucket = Math.max(1, ...buckets.map((b) => b.total));

  const top = (topCards ?? []) as unknown as Array<{
    id: string;
    card_number: string;
    purchases_count: number;
    lifetime_spent_cents: number;
    customer: { full_name: string } | null;
  }>;

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="mb-1 text-2xl font-bold">Reportes</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Últimos 30 días · organización {membership.organizationName}
      </p>

      <section className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Ventas (30 d)" value={String(salesCount)} />
        <StatTile label="Facturación" value={formatColones(totalCents)} />
        <StatTile label="Ticket promedio" value={formatColones(avgTicket)} />
        <StatTile
          label="Ventas con tarjeta"
          value={`${cfShare}%`}
          hint={`${withCard} de ${salesCount}`}
        />
        <StatTile
          label="Tarjetas activas"
          value={String(activeCards ?? 0)}
        />
      </section>

      <section className="mb-6 rounded-lg border p-4">
        <h2 className="mb-3 text-sm font-semibold text-muted-foreground">
          Ventas por día · últimos 14 días
        </h2>
        <div className="flex h-40 items-end gap-1">
          {buckets.map((b) => (
            <div
              key={b.date}
              className="group relative flex-1"
              title={`${b.date} · ${formatColones(b.total)} · ${b.count} venta(s)`}
            >
              <div
                className="w-full rounded-t bg-primary/80 transition-all group-hover:bg-primary"
                style={{
                  height: `${Math.round((b.total / maxBucket) * 100)}%`,
                  minHeight: b.total > 0 ? "4px" : "0",
                }}
              />
            </div>
          ))}
        </div>
        <div className="mt-1 flex justify-between text-[10px] text-muted-foreground">
          <span>{buckets[0]?.date}</span>
          <span>{buckets[buckets.length - 1]?.date}</span>
        </div>
      </section>

      <section className="rounded-lg border">
        <div className="border-b bg-muted/40 px-4 py-2.5">
          <h2 className="text-sm font-semibold text-muted-foreground">
            Top 10 clientes por gasto histórico
          </h2>
        </div>
        <table className="w-full text-sm">
          <thead className="text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">#</th>
              <th className="px-4 py-2 font-medium">Cliente</th>
              <th className="px-4 py-2 font-medium">Tarjeta</th>
              <th className="px-4 py-2 font-medium">Compras</th>
              <th className="px-4 py-2 font-medium">Total gastado</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {top.length === 0 && (
              <tr>
                <td
                  colSpan={5}
                  className="px-4 py-6 text-center text-muted-foreground"
                >
                  Aún no hay datos suficientes.
                </td>
              </tr>
            )}
            {top.map((row, i) => (
              <tr key={row.id} className="hover:bg-muted/30">
                <td className="px-4 py-2 tabular-nums text-muted-foreground">
                  {i + 1}
                </td>
                <td className="px-4 py-2">
                  {row.customer?.full_name ?? "—"}
                </td>
                <td className="px-4 py-2 font-mono text-xs">
                  {row.card_number}
                </td>
                <td className="px-4 py-2 tabular-nums">
                  {row.purchases_count}
                </td>
                <td className="px-4 py-2 tabular-nums">
                  {formatColones(row.lifetime_spent_cents)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </main>
  );
}

function StatTile({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border bg-card p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="mt-0.5 text-[10px] text-muted-foreground">{hint}</p>}
    </div>
  );
}
