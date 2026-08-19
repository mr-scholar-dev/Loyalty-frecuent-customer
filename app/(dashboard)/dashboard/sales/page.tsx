import type { Metadata } from "next";
import Link from "next/link";
import { Receipt } from "lucide-react";
import { getActiveMembership } from "@/lib/supabase/auth";
import { createClient } from "@/lib/supabase/server";
import { hasPermission } from "@/lib/permissions/has-permission";
import { EmptyState } from "@/components/dashboard/EmptyState";
import { buttonVariants } from "@/components/ui/button";

export const metadata: Metadata = { title: "Ventas" };
export const dynamic = "force-dynamic";

interface SaleRow {
  id: string;
  total_cents: number;
  status: string;
  currency: string;
  created_at: string;
  customer: { full_name: string } | null;
  card: { card_number: string } | null;
  invoices: Array<{ folio: string; status: string }>;
}

function formatMoney(cents: number, currency: string): string {
  const amount = Math.round(cents / 100);
  return new Intl.NumberFormat("es-CR", {
    style: "currency",
    currency,
    maximumFractionDigits: 0,
  }).format(amount);
}

function statusLabel(status: string): string {
  return status === "voided"
    ? "Anulada"
    : status === "completed"
      ? "Completada"
      : status === "pending"
        ? "Pendiente"
        : status;
}

function statusClass(status: string): string {
  if (status === "voided") return "bg-destructive/10 text-destructive";
  if (status === "completed")
    return "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400";
  return "bg-amber-500/10 text-amber-600 dark:text-amber-400";
}

export default async function SalesPage() {
  const membership = await getActiveMembership();
  if (!membership) return null;

  const canRead = await hasPermission(
    membership.organizationId,
    "sale.read",
  );
  const canCreate = await hasPermission(
    membership.organizationId,
    "sale.create",
  );

  const supabase = await createClient();
  const { data } = canRead
    ? await supabase
        .from("sales")
        .select(
          `
          id, total_cents, status, currency, created_at,
          customer:customers ( full_name ),
          card:cards ( card_number ),
          invoices ( folio, status )
          `,
        )
        .eq("organization_id", membership.organizationId)
        .order("created_at", { ascending: false })
        .limit(100)
    : { data: [] };

  const rows = (data ?? []) as unknown as SaleRow[];

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <div className="mb-5 flex items-start justify-between">
        <div>
          <h1 className="mb-1 text-2xl font-bold">Ventas</h1>
          <p className="text-sm text-muted-foreground">
            Registro de ventas y facturas emitidas.
          </p>
        </div>
        {canCreate && (
          <Link
            href={"/dashboard/sales/new" as never}
            className={buttonVariants()}
          >
            Nueva venta
          </Link>
        )}
      </div>

      {!canRead ? (
        <p className="rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">
          Tu rol no incluye <code>sale.read</code>.
        </p>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Receipt}
          title="Sin ventas todavía"
          description="Cuando registres la primera venta aparecerá aquí junto con su factura."
          action={
            canCreate
              ? {
                  label: "Nueva venta",
                  href: "/dashboard/sales/new" as never,
                }
              : undefined
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-muted-foreground">
              <tr>
                <th className="px-4 py-2.5 font-medium">Fecha</th>
                <th className="px-4 py-2.5 font-medium">Cliente</th>
                <th className="px-4 py-2.5 font-medium">Tarjeta</th>
                <th className="px-4 py-2.5 font-medium">Factura</th>
                <th className="px-4 py-2.5 font-medium">Total</th>
                <th className="px-4 py-2.5 font-medium">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((row) => {
                const invoice = row.invoices?.[0];
                return (
                  <tr key={row.id} className="hover:bg-muted/30">
                    <td className="px-4 py-2.5 text-xs text-muted-foreground">
                      {new Date(row.created_at).toLocaleString("es-CR")}
                    </td>
                    <td className="px-4 py-2.5">
                      {row.customer?.full_name ?? (
                        <span className="text-muted-foreground">
                          (sin cliente)
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs">
                      {row.card?.card_number ?? "—"}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs">
                      {invoice ? (
                        <>
                          {invoice.folio}
                          {invoice.status === "voided" && (
                            <span className="ml-1 text-destructive">
                              (anulada)
                            </span>
                          )}
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-4 py-2.5 tabular-nums">
                      {formatMoney(row.total_cents, row.currency)}
                    </td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`inline-block rounded-full px-2.5 py-1 text-xs font-medium ${statusClass(row.status)}`}
                      >
                        {statusLabel(row.status)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
