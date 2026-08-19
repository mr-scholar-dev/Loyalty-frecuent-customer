"use client";

import { useMemo, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  createSaleAction,
  type PaymentInput,
  type SaleItemInput,
} from "@/actions/sales";
import { searchMemberships } from "@/actions/scan";
import type { StaffMembershipView } from "@/lib/loyalty/scan-types";

interface Props {
  organizationId: string;
}

interface ItemRow {
  name: string;
  quantity: string;
  unitPrice: string;
}

const EMPTY_ITEM: ItemRow = { name: "", quantity: "1", unitPrice: "" };

function toCents(value: string): number {
  const n = Number.parseFloat(value.replace(",", "."));
  if (!Number.isFinite(n)) return 0;
  return Math.round(n * 100);
}

function formatColones(cents: number): string {
  return new Intl.NumberFormat("es-CR", {
    style: "currency",
    currency: "CRC",
    maximumFractionDigits: 0,
  }).format(Math.round(cents / 100));
}

export function NewSaleForm({ organizationId }: Props) {
  const router = useRouter();
  const [items, setItems] = useState<ItemRow[]>([{ ...EMPTY_ITEM }]);
  const [method, setMethod] =
    useState<PaymentInput["method"]>("cash");
  const [reference, setReference] = useState("");
  const [notes, setNotes] = useState("");
  const [customerQuery, setCustomerQuery] = useState("");
  const [candidates, setCandidates] = useState<StaffMembershipView[]>([]);
  const [selected, setSelected] = useState<StaffMembershipView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const [isSearching, startSearch] = useTransition();

  const subtotalCents = useMemo(
    () =>
      items.reduce((acc, row) => {
        const q = Number.parseFloat(row.quantity.replace(",", ".")) || 0;
        return acc + Math.round(q * toCents(row.unitPrice));
      }, 0),
    [items],
  );

  function updateItem(idx: number, patch: Partial<ItemRow>) {
    setItems((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
  }
  function addItem() {
    setItems((prev) => [...prev, { ...EMPTY_ITEM }]);
  }
  function removeItem(idx: number) {
    setItems((prev) =>
      prev.length === 1 ? prev : prev.filter((_, i) => i !== idx),
    );
  }

  function findCustomer() {
    const q = customerQuery.trim();
    if (!q) {
      setCandidates([]);
      return;
    }
    startSearch(async () => {
      const results = await searchMemberships(q);
      setCandidates(results);
      if (results.length === 1) setSelected(results[0]!);
    });
  }

  function selectCandidate(view: StaffMembershipView) {
    setSelected(view);
    setCandidates([]);
  }

  function clearCustomer() {
    setSelected(null);
    setCustomerQuery("");
    setCandidates([]);
  }

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);

    const cleanItems: SaleItemInput[] = items
      .map((r) => ({
        name: r.name.trim(),
        quantity: Number.parseFloat(r.quantity.replace(",", ".")) || 0,
        unitPriceCents: toCents(r.unitPrice),
      }))
      .filter((i) => i.name && i.quantity > 0 && i.unitPriceCents > 0);

    if (cleanItems.length === 0) {
      setError("Agrega al menos una línea con nombre, cantidad y precio.");
      return;
    }

    const total = cleanItems.reduce(
      (acc, i) => acc + Math.round(i.quantity * i.unitPriceCents),
      0,
    );
    const payments: PaymentInput[] = [
      { method, amountCents: total, reference: reference.trim() || null },
    ];

    startTransition(async () => {
      const idempotencyKey =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random()}`;

      const result = await createSaleAction({
        organizationId,
        items: cleanItems,
        payments,
        totalCents: total,
        notes: notes.trim() || null,
        customerId: null,
        cardId: null,
        // Nota: en Fase 1 aún no hay un endpoint público que devuelva card_id
        // por scan; el componente identifica al cliente para mostrarlo, pero
        // hasta Fase 3 (integración con scan console) no se pasa el card_id.
        // La venta queda registrada; en Fase 3 se completa la asociación.
        idempotencyKey,
        emitInvoice: true,
      });

      if (!result.ok) {
        setError(
          result.reason === "not_authorized"
            ? "No tienes permiso para crear ventas."
            : result.reason === "total_mismatch"
              ? "Los totales no cuadran. Revisa las líneas."
              : result.reason === "payments_mismatch"
                ? "El pago no coincide con el total."
                : "No se pudo registrar la venta. Intenta de nuevo.",
        );
        return;
      }

      router.push("/dashboard/sales" as never);
      router.refresh();
    });
  }

  return (
    <form onSubmit={submit} className="space-y-6" noValidate>
      <section className="space-y-3 rounded-lg border p-4">
        <h2 className="font-semibold">Cliente (opcional)</h2>
        {selected ? (
          <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2">
            <div>
              <p className="font-medium">{selected.customerFullName}</p>
              <p className="text-xs text-muted-foreground">
                Placa {selected.licensePlate}
              </p>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={clearCustomer}
            >
              Cambiar
            </Button>
          </div>
        ) : (
          <>
            <div className="flex gap-2">
              <Input
                value={customerQuery}
                onChange={(e) => setCustomerQuery(e.target.value)}
                placeholder="Nombre, teléfono o placa"
                aria-label="Buscar cliente"
              />
              <Button
                type="button"
                variant="secondary"
                disabled={isSearching}
                onClick={findCustomer}
              >
                Buscar
              </Button>
            </div>
            {candidates.length > 0 && (
              <ul className="rounded-md border divide-y">
                {candidates.slice(0, 8).map((c) => (
                  <li key={c.membershipId}>
                    <button
                      type="button"
                      onClick={() => selectCandidate(c)}
                      className="w-full px-3 py-2 text-left hover:bg-muted"
                    >
                      <span className="font-medium">{c.customerFullName}</span>{" "}
                      <span className="text-xs text-muted-foreground">
                        · {c.licensePlate}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </section>

      <section className="space-y-3 rounded-lg border p-4">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Líneas</h2>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={addItem}
          >
            + Línea
          </Button>
        </div>
        <div className="space-y-2">
          {items.map((row, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_80px_120px_36px] gap-2">
              <Input
                placeholder="Descripción"
                value={row.name}
                onChange={(e) => updateItem(idx, { name: e.target.value })}
                aria-label={`Descripción de la línea ${idx + 1}`}
              />
              <Input
                type="text"
                inputMode="decimal"
                placeholder="Cant."
                value={row.quantity}
                onChange={(e) => updateItem(idx, { quantity: e.target.value })}
                aria-label={`Cantidad de la línea ${idx + 1}`}
              />
              <Input
                type="text"
                inputMode="decimal"
                placeholder="Precio ₡"
                value={row.unitPrice}
                onChange={(e) => updateItem(idx, { unitPrice: e.target.value })}
                aria-label={`Precio unitario de la línea ${idx + 1}`}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => removeItem(idx)}
                disabled={items.length === 1}
                aria-label={`Eliminar línea ${idx + 1}`}
              >
                <Trash2 className="h-4 w-4" aria-hidden />
              </Button>
            </div>
          ))}
        </div>
      </section>

      <section className="space-y-3 rounded-lg border p-4">
        <h2 className="font-semibold">Pago</h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="method">Método</Label>
            <select
              id="method"
              value={method}
              onChange={(e) =>
                setMethod(e.target.value as PaymentInput["method"])
              }
              className="h-11 w-full rounded-md border border-input bg-background px-3 text-sm"
            >
              <option value="cash">Efectivo</option>
              <option value="card">Tarjeta</option>
              <option value="transfer">Transferencia</option>
              <option value="sinpe">SINPE</option>
              <option value="credit">Crédito</option>
              <option value="other">Otro</option>
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="reference">Referencia (opcional)</Label>
            <Input
              id="reference"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder="Nº aprobación / SINPE"
            />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="notes">Notas</Label>
          <Input
            id="notes"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Notas internas de la venta"
          />
        </div>
      </section>

      <div className="flex items-center justify-between rounded-lg border bg-muted/30 px-4 py-3">
        <span className="text-sm text-muted-foreground">Total</span>
        <span className="text-xl font-semibold tabular-nums">
          {formatColones(subtotalCents)}
        </span>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive"
        >
          {error}
        </p>
      )}

      <Button
        type="submit"
        size="lg"
        className="w-full"
        disabled={isPending || subtotalCents === 0}
      >
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {isPending ? "Registrando…" : "Registrar venta y emitir factura"}
      </Button>
    </form>
  );
}
