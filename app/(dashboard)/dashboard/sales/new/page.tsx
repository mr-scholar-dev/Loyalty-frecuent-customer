import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { getActiveMembership } from "@/lib/supabase/auth";
import { hasPermission } from "@/lib/permissions/has-permission";
import { NewSaleForm } from "@/components/dashboard/NewSaleForm";

export const metadata: Metadata = { title: "Nueva venta" };
export const dynamic = "force-dynamic";

export default async function NewSalePage() {
  const membership = await getActiveMembership();
  if (!membership) redirect("/login");
  const canCreate = await hasPermission(
    membership.organizationId,
    "sale.create",
  );
  if (!canCreate) redirect("/dashboard/sales" as never);

  return (
    <main className="mx-auto max-w-3xl px-4 py-8">
      <h1 className="mb-1 text-2xl font-bold">Nueva venta</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Identifica al cliente frecuente (opcional), captura las líneas y el
        pago. El sistema emite un comprobante interno y actualiza la tarjeta.
      </p>
      <NewSaleForm organizationId={membership.organizationId} />
    </main>
  );
}
