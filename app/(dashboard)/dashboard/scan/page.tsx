import type { Metadata } from "next";
import { ScanLine } from "lucide-react";
import { ScanConsole } from "@/components/scanner/ScanConsole";

export const metadata: Metadata = {
  title: "Registrar visita",
};

/**
 * Staff console (§10 Flujo D/E/F): find a customer's card by plate, phone or
 * name (or by scanning the QR) and register a paid visit / redeem a reward.
 * Runs under the employee session — RLS scopes everything to their org.
 */
export default function ScanPage() {
  return (
    <main className="mx-auto max-w-md px-4 py-8">
      <div className="mb-1 flex items-center gap-2">
        <ScanLine className="h-6 w-6 text-primary" aria-hidden />
        <h1 className="text-2xl font-bold">Registrar visita</h1>
      </div>
      <p className="mb-6 text-sm text-muted-foreground">
        Busca al cliente por su placa, teléfono o nombre y registra su lavado.
      </p>

      <ScanConsole />

      <div className="mt-8 rounded-lg border bg-muted/40 p-4 text-xs text-muted-foreground">
        <p className="mb-1 font-semibold text-foreground">Consejo</p>
        <p>
          Lo más rápido es escribir la <strong>placa</strong> del vehículo. Si
          hay varias coincidencias, elige la correcta de la lista. Solo verás
          clientes de tu organización.
        </p>
      </div>
    </main>
  );
}
