-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 2 · Ventas y facturación
--
-- Objetivo: conectar ventas y facturación al perfil del cliente frecuente.
-- Toda la mutación importante entra por RPCs SECURITY DEFINER en el archivo
-- 20260819130100_cf2_sales_rpcs.sql. Este archivo solo define tablas, enums,
-- índices, RLS mínimas y extiende audit_logs con la FK diferida a sales.
--
-- Notas de arquitectura:
--   * `sales.status` y `invoices.status` habilitan estados de anulación
--     (voided/credited) sin borrar registros — cumple §12 (integridad).
--   * `sale_items` guarda snapshot de precio (line_total_cents) para que la
--     factura sea auditable aunque el catálogo cambie después.
--   * `payments` puede tener múltiples registros por venta (efectivo + tarjeta
--     mixto). El importe total no se recalcula: se valida en el RPC.
--   * `invoices` tiene columnas para el provider externo (Hacienda CR) desde
--     Fase 1 aunque solo se use en Fase 3, para no migrar datos después.
--   * `loyalty_events.source_sale_id` conecta el ledger de fidelidad con la
--     venta que lo generó, así `sale_void` puede revertir automáticamente.
-- ============================================================================

-- 1. Enums --------------------------------------------------------------------
create type public.sale_status as enum (
  'pending',    -- creada, sin factura ni pago confirmado (venta abierta)
  'completed',  -- pagada y con factura emitida
  'voided'      -- anulada (con motivo y auditoría)
);

create type public.payment_method as enum (
  'cash',
  'card',
  'transfer',   -- SINPE Móvil, transferencia bancaria
  'sinpe',      -- SINPE tradicional
  'credit',     -- crédito a cliente (no crea deuda interna, solo se registra)
  'other'
);

create type public.invoice_status as enum (
  'issued',     -- factura emitida (interna o externa)
  'voided',     -- anulada (con nota de anulación)
  'credited'    -- se emitió nota de crédito parcial/total
);

create type public.invoice_provider as enum (
  'internal',      -- comprobante interno (folio propio)
  'hacienda_cr',   -- Fase 3 · factura electrónica CR
  'external'       -- factura originada en un POS externo, solo referencia
);

-- 2. sales --------------------------------------------------------------------
create table public.sales (
  id                uuid primary key default gen_random_uuid(),
  organization_id   uuid not null references public.organizations(id) on delete cascade,
  branch_id         uuid references public.branches(id) on delete set null,
  customer_id       uuid references public.customers(id) on delete set null,
  card_id           uuid references public.cards(id) on delete set null,
  cashier_id        uuid references auth.users(id) on delete set null,

  currency          text not null default 'CRC' check (currency in ('CRC','USD')),
  subtotal_cents    bigint not null check (subtotal_cents >= 0),
  tax_cents         bigint not null default 0 check (tax_cents >= 0),
  discount_cents    bigint not null default 0 check (discount_cents >= 0),
  total_cents       bigint not null check (total_cents >= 0),

  status            public.sale_status not null default 'completed',
  external_folio    text,                  -- folio del POS externo, si aplica
  idempotency_key   text,                  -- (org, key) unique cuando no nulo
  notes             text,
  void_reason       text,
  voided_at         timestamptz,
  voided_by         uuid references auth.users(id) on delete set null,

  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);
create index sales_organization_id_idx on public.sales (organization_id, created_at desc);
create index sales_customer_id_idx     on public.sales (customer_id) where customer_id is not null;
create index sales_card_id_idx         on public.sales (card_id)     where card_id is not null;
create index sales_status_idx          on public.sales (organization_id, status);
create unique index sales_idempotency_key_unique
  on public.sales (organization_id, idempotency_key)
  where idempotency_key is not null;
create unique index sales_external_folio_unique
  on public.sales (organization_id, external_folio)
  where external_folio is not null;
create trigger set_updated_at before update on public.sales
  for each row execute function public.set_updated_at();

-- 3. sale_items ---------------------------------------------------------------
create table public.sale_items (
  id                uuid primary key default gen_random_uuid(),
  sale_id           uuid not null references public.sales(id) on delete cascade,
  organization_id   uuid not null references public.organizations(id) on delete cascade,
  position          integer not null default 0,
  name              text not null,
  product_ref       text,                  -- SKU o referencia al catálogo (Fase 4)
  quantity          numeric(12,3) not null check (quantity > 0),
  unit_price_cents  bigint not null check (unit_price_cents >= 0),
  line_total_cents  bigint not null check (line_total_cents >= 0),
  tax_rate_bps      integer not null default 0 check (tax_rate_bps between 0 and 10000),
  created_at        timestamptz not null default now()
);
create index sale_items_sale_id_idx         on public.sale_items (sale_id);
create index sale_items_organization_id_idx on public.sale_items (organization_id);

-- 4. payments -----------------------------------------------------------------
create table public.payments (
  id                uuid primary key default gen_random_uuid(),
  sale_id           uuid not null references public.sales(id) on delete cascade,
  organization_id   uuid not null references public.organizations(id) on delete cascade,
  method            public.payment_method not null,
  amount_cents      bigint not null check (amount_cents > 0),
  reference         text,                  -- número de aprobación / SINPE / etc.
  created_at        timestamptz not null default now()
);
create index payments_sale_id_idx         on public.payments (sale_id);
create index payments_organization_id_idx on public.payments (organization_id);

-- 5. invoices -----------------------------------------------------------------
create table public.invoices (
  id                uuid primary key default gen_random_uuid(),
  sale_id           uuid not null unique references public.sales(id) on delete cascade,
  organization_id   uuid not null references public.organizations(id) on delete cascade,
  provider          public.invoice_provider not null default 'internal',
  folio             text not null,         -- único por (org, folio)
  status            public.invoice_status not null default 'issued',
  external_id       text,                  -- id devuelto por el proveedor externo (Fase 3)
  xml_payload       jsonb,                 -- XML firmado (Fase 3)
  hacienda_status   text,                  -- estado devuelto por Hacienda CR
  signed_at         timestamptz,
  emitted_at        timestamptz not null default now(),
  void_reason       text,
  voided_at         timestamptz,
  voided_by         uuid references auth.users(id) on delete set null,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  unique (organization_id, folio)
);
create index invoices_organization_id_idx on public.invoices (organization_id, emitted_at desc);
create index invoices_status_idx          on public.invoices (organization_id, status);
create trigger set_updated_at before update on public.invoices
  for each row execute function public.set_updated_at();

-- 6. invoice_events (bitácora de estados) ------------------------------------
create table public.invoice_events (
  id              uuid primary key default gen_random_uuid(),
  invoice_id      uuid not null references public.invoices(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  event           text not null,           -- 'issued' | 'voided' | 'credited' | 'signed'
  actor_user_id   uuid references auth.users(id) on delete set null,
  reason          text,
  metadata        jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now()
);
create index invoice_events_invoice_id_idx     on public.invoice_events (invoice_id);
create index invoice_events_organization_id_idx on public.invoice_events (organization_id);

-- 7. Enlace loyalty_events → sales para reversión automática -----------------
alter table public.loyalty_events
  add column if not exists source_sale_id uuid references public.sales(id) on delete set null;
create index if not exists loyalty_events_source_sale_id_idx
  on public.loyalty_events (source_sale_id)
  where source_sale_id is not null;

-- 8. audit_logs.sale_id: agregar la FK diferida en Fase 1 --------------------
alter table public.audit_logs
  add constraint audit_logs_sale_id_fkey
  foreign key (sale_id) references public.sales(id) on delete set null
  not valid;
-- NOT VALID: no bloquea la migración si la tabla ya tiene filas históricas.

-- 9. Contador de folios por organización (para provider='internal') ----------
create table public.invoice_folio_counters (
  organization_id uuid primary key references public.organizations(id) on delete cascade,
  next_value      bigint not null default 1
);
alter table public.invoice_folio_counters enable row level security;

-- 10. RLS ---------------------------------------------------------------------
alter table public.sales           enable row level security;
alter table public.sale_items      enable row level security;
alter table public.payments        enable row level security;
alter table public.invoices        enable row level security;
alter table public.invoice_events  enable row level security;

grant select on
  public.sales, public.sale_items, public.payments, public.invoices,
  public.invoice_events
  to authenticated;
-- Todas las mutaciones sobre estas tablas viajan por SECURITY DEFINER RPCs
-- (sale_create, sale_void, invoice_emit, invoice_void). No hay policies de
-- escritura para authenticated: si alguien intenta un INSERT/UPDATE/DELETE
-- directo desde el cliente, RLS lo rechaza.

create policy sales_select on public.sales
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'sale.read')));

create policy sale_items_select on public.sale_items
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'sale.read')));

create policy payments_select on public.payments
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'sale.read')));

create policy invoices_select on public.invoices
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'invoice.read')));

create policy invoice_events_select on public.invoice_events
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'invoice.read')));

comment on table public.sales is
  'Venta al cliente. Ledger append-only: las anulaciones cambian status a voided, no borran filas. Idempotencia opcional por (org, idempotency_key) o (org, external_folio).';
comment on table public.invoices is
  'Factura de la venta. `provider=internal` en Fase 2; Fase 3 usa hacienda_cr con XML firmado sin cambiar el esquema.';
comment on column public.loyalty_events.source_sale_id is
  'Venta que generó el evento. Permite a sale_void revertir automáticamente los eventos derivados.';

-- ============================================================================
-- down (manual):
--   drop policy if exists invoice_events_select on public.invoice_events;
--   drop policy if exists invoices_select       on public.invoices;
--   drop policy if exists payments_select       on public.payments;
--   drop policy if exists sale_items_select     on public.sale_items;
--   drop policy if exists sales_select          on public.sales;
--
--   drop table if exists public.invoice_folio_counters;
--   alter table public.audit_logs drop constraint if exists audit_logs_sale_id_fkey;
--   drop index if exists public.loyalty_events_source_sale_id_idx;
--   alter table public.loyalty_events drop column if exists source_sale_id;
--
--   drop table if exists public.invoice_events;
--   drop table if exists public.invoices;
--   drop table if exists public.payments;
--   drop table if exists public.sale_items;
--   drop table if exists public.sales;
--
--   drop type if exists public.invoice_provider;
--   drop type if exists public.invoice_status;
--   drop type if exists public.payment_method;
--   drop type if exists public.sale_status;
-- ============================================================================
