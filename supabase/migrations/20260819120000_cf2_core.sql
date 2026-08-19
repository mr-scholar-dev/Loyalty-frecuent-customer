-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 1 · Núcleo
--
-- Alcance:
--   1. Extensión enum member_role con roles por departamento (admin, cashier,
--      sales, auditor, support). Se preservan owner/manager/employee.
--   2. Nuevo enum card_status para la tabla `cards`.
--   3. Nueva tabla `cards`: identifica al cliente y sirve de puente entre
--      cliente ↔ venta ↔ factura ↔ beneficios. Un cliente puede tener N cards;
--      el vehículo pasa a ser opcional para abrir a negocios no automotrices.
--   4. Nuevas tablas del modelo de permisos granular:
--        permissions            — catálogo estático (semilla desde este archivo)
--        role_permissions       — plantilla rol → permisos
--        member_permissions     — overrides por miembro
--   5. Extensión de `customers` con datos requeridos por §8 del spec:
--      national_id, birthdate, registered_by, registered_branch_id.
--   6. Extensión de `audit_logs` con card_id, sale_id y reason (columnas
--      opcionales; sale_id sin FK — la tabla `sales` llega en Fase 2).
--   7. Helper RLS `has_permission(org, perm)` sin sustituir a `has_org_role`.
--      La migración de policies ocurre en Fase 2 junto con las tablas de venta.
--   8. Backfill: 1 card por membership existente reutilizando su token público.
--
-- Notas:
--   * Los valores `role` en role_permissions y member_permissions se guardan
--     como TEXT con CHECK, no como el enum. Esto evita la restricción de
--     PostgreSQL que impide usar nuevos valores de enum dentro de la misma
--     transacción donde se agregan, y deja abierta la puerta a roles
--     personalizados por organización en el futuro.
--   * Los `permission` slugs viven como TEXT con FK a `permissions(slug)` para
--     que agregar un nuevo permiso sea un simple INSERT.
--   * Todas las tablas nuevas tienen RLS habilitado desde el inicio.
--   * Migración reversible: ver bloque `-- down` al pie.
-- ============================================================================

-- 1. Extensiones de enums -----------------------------------------------------
-- ADD VALUE es one-way en Postgres; los nuevos valores no se pueden usar en la
-- misma transacción, por eso ninguna otra sentencia de este archivo los
-- referencia como enum literal.
alter type public.member_role add value if not exists 'admin';
alter type public.member_role add value if not exists 'cashier';
alter type public.member_role add value if not exists 'sales';
alter type public.member_role add value if not exists 'auditor';
alter type public.member_role add value if not exists 'support';

-- 2. Enum de estado de tarjeta (nuevo, sin la restricción del ADD VALUE) ------
create type public.card_status as enum (
  'active',
  'inactive',
  'suspended',
  'cancelled',
  'expired'
);

-- 3. Tabla cards --------------------------------------------------------------
-- Un cliente puede tener varias cards. `vehicle_id` es opcional; para
-- servicentros existentes se sigue asociando al vehículo. `membership_id`
-- vincula (opcionalmente) con la membresía visit_count existente durante la
-- convivencia entre modelos.
create table public.cards (
  id                   uuid primary key default gen_random_uuid(),
  organization_id      uuid not null references public.organizations(id) on delete cascade,
  customer_id          uuid not null references public.customers(id) on delete cascade,
  vehicle_id           uuid references public.vehicles(id) on delete set null,
  membership_id        uuid references public.memberships(id) on delete set null,
  branch_id            uuid references public.branches(id) on delete set null,
  -- Número visible para el cajero (secuencial por org, generado en la app).
  card_number          text not null,
  -- Token público reutilizable con el mismo esquema hash+prefix de memberships.
  public_token_hash    text not null,
  public_token_prefix  text not null,
  status               public.card_status not null default 'active',
  tier                 text,
  created_at           timestamptz not null default now(),
  activated_at         timestamptz,
  expires_at           timestamptz,
  last_used_at         timestamptz,
  created_by           uuid references auth.users(id) on delete set null,
  -- Proyecciones: se actualizan en la misma tx que la venta (Fase 2). Aquí
  -- viven ya con defaults para que UI y reportes puedan leerlas sin joins.
  purchases_count      integer not null default 0,
  lifetime_spent_cents bigint  not null default 0 check (lifetime_spent_cents >= 0),
  updated_at           timestamptz not null default now(),
  unique (organization_id, card_number),
  unique (public_token_hash)
);
create index cards_organization_id_idx on public.cards (organization_id);
create index cards_customer_id_idx     on public.cards (customer_id);
create index cards_vehicle_id_idx      on public.cards (vehicle_id) where vehicle_id is not null;
create index cards_membership_id_idx   on public.cards (membership_id) where membership_id is not null;
create index cards_status_idx          on public.cards (organization_id, status);
create index cards_token_prefix_idx    on public.cards (public_token_prefix);
create trigger set_updated_at before update on public.cards
  for each row execute function public.set_updated_at();

-- 4. Extensiones de customers -------------------------------------------------
alter table public.customers add column if not exists national_id text;
alter table public.customers add column if not exists birthdate  date;
alter table public.customers add column if not exists registered_by       uuid references auth.users(id)     on delete set null;
alter table public.customers add column if not exists registered_branch_id uuid references public.branches(id) on delete set null;

-- Dedupe: cédula única por organización cuando existe.
create unique index if not exists customers_org_national_id_unique
  on public.customers (organization_id, national_id)
  where national_id is not null;
-- Dedupe por email (case-insensitive) cuando existe.
create unique index if not exists customers_org_email_unique
  on public.customers (organization_id, lower(email))
  where email is not null;

-- 5. Catálogo de permisos + plantillas ---------------------------------------
create table public.permissions (
  slug        text primary key,
  description text not null,
  created_at  timestamptz not null default now()
);

insert into public.permissions (slug, description) values
  ('customer.create',   'Crear clientes'),
  ('customer.read',     'Consultar clientes'),
  ('customer.update',   'Editar clientes'),
  ('customer.archive',  'Archivar o restaurar clientes'),
  ('card.create',       'Crear tarjetas'),
  ('card.activate',     'Activar tarjetas'),
  ('card.disable',      'Suspender o desactivar tarjetas'),
  ('card.read',         'Consultar tarjetas'),
  ('card.reissue',      'Reemitir tarjetas'),
  ('sale.create',       'Registrar ventas'),
  ('sale.read',         'Consultar ventas'),
  ('sale.void',         'Anular ventas'),
  ('invoice.read',      'Consultar facturas'),
  ('invoice.emit',      'Emitir facturas'),
  ('invoice.void',      'Anular facturas'),
  ('benefit.adjust',    'Ajustar beneficios manualmente'),
  ('benefit.redeem',    'Canjear beneficios'),
  ('program.manage',    'Configurar programa de fidelidad'),
  ('reports.view',      'Ver reportes'),
  ('roles.manage',      'Administrar roles y permisos'),
  ('audit.view',        'Consultar auditoría'),
  ('branches.manage',   'Administrar sucursales'),
  ('team.invite',       'Invitar miembros del equipo'),
  ('settings.manage',   'Configurar la organización');

-- Plantilla rol → permisos.
create table public.role_permissions (
  role       text not null check (role in (
    'owner','admin','manager','cashier','sales','auditor','support','employee'
  )),
  permission text not null references public.permissions(slug) on delete cascade,
  primary key (role, permission)
);

-- Semilla de plantillas. Las plantillas se pueden reconfigurar por
-- organización desde la UI (roles.manage). owner/admin son superusuarios; el
-- resto sigue el spec §5.
insert into public.role_permissions (role, permission)
select 'owner', slug from public.permissions;
insert into public.role_permissions (role, permission)
select 'admin', slug from public.permissions;

insert into public.role_permissions (role, permission) values
  ('manager','customer.read'),('manager','customer.update'),
  ('manager','card.read'),('manager','card.activate'),('manager','card.disable'),
  ('manager','sale.read'),('manager','sale.void'),
  ('manager','invoice.read'),('manager','invoice.void'),
  ('manager','benefit.adjust'),('manager','benefit.redeem'),
  ('manager','reports.view'),('manager','audit.view'),
  ('manager','team.invite'),
  -- Cajero: opera venta y tarjeta, no toca configuración.
  ('cashier','customer.create'),('cashier','customer.read'),('cashier','customer.update'),
  ('cashier','card.create'),('cashier','card.read'),
  ('cashier','sale.create'),('cashier','sale.read'),
  ('cashier','invoice.emit'),('cashier','invoice.read'),
  ('cashier','benefit.redeem'),
  -- Ventas: puede crear ventas pero no facturar/anular ni tocar clientes nuevos.
  ('sales','customer.read'),
  ('sales','card.read'),
  ('sales','sale.create'),('sales','sale.read'),
  ('sales','invoice.read'),
  -- Auditor: solo lectura.
  ('auditor','customer.read'),
  ('auditor','card.read'),
  ('auditor','sale.read'),
  ('auditor','invoice.read'),
  ('auditor','reports.view'),
  ('auditor','audit.view'),
  -- Soporte: lectura + editar clientes básicos.
  ('support','customer.read'),('support','customer.update'),
  ('support','card.read'),
  ('support','sale.read'),
  ('support','invoice.read'),
  -- Empleado (compat, mismo perfil que estaba en lib/permissions/roles.ts).
  ('employee','customer.read'),
  ('employee','card.read'),
  ('employee','sale.create'),
  ('employee','benefit.redeem');

-- Overrides por miembro. `granted=false` revoca un permiso que su plantilla
-- otorga; `granted=true` concede uno que su plantilla no incluye.
create table public.member_permissions (
  organization_member_id uuid not null references public.organization_members(id) on delete cascade,
  permission             text not null references public.permissions(slug) on delete cascade,
  granted                boolean not null,
  created_at             timestamptz not null default now(),
  created_by             uuid references auth.users(id) on delete set null,
  primary key (organization_member_id, permission)
);
create index member_permissions_member_idx on public.member_permissions (organization_member_id);

-- 6. Extensión de audit_logs --------------------------------------------------
alter table public.audit_logs add column if not exists card_id uuid references public.cards(id) on delete set null;
alter table public.audit_logs add column if not exists sale_id uuid; -- FK en Fase 2
alter table public.audit_logs add column if not exists reason  text;
create index if not exists audit_logs_card_id_idx on public.audit_logs (card_id) where card_id is not null;
create index if not exists audit_logs_sale_id_idx on public.audit_logs (sale_id) where sale_id is not null;

-- 7. Helper RLS has_permission ------------------------------------------------
-- Combina role_permissions (plantilla) con member_permissions (override). Un
-- override con granted=false revoca; granted=true concede. Superadmin siempre.
create or replace function public.has_permission(p_org uuid, p_perm text)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select public.is_platform_admin()
    or exists (
      select 1
      from public.organization_members m
      where m.organization_id = p_org
        and m.user_id = auth.uid()
        and m.status = 'active'
        and (
          -- Override explícito de concesión…
          exists (
            select 1
            from public.member_permissions mp
            where mp.organization_member_id = m.id
              and mp.permission = p_perm
              and mp.granted = true
          )
          or (
            -- …o plantilla del rol otorga el permiso y NO hay revocación.
            exists (
              select 1
              from public.role_permissions rp
              where rp.role = m.role::text
                and rp.permission = p_perm
            )
            and not exists (
              select 1
              from public.member_permissions mp
              where mp.organization_member_id = m.id
                and mp.permission = p_perm
                and mp.granted = false
            )
          )
        )
    );
$$;

revoke all on function public.has_permission(uuid, text) from public;
grant execute on function public.has_permission(uuid, text) to authenticated;

-- 8. RLS de las tablas nuevas ------------------------------------------------
alter table public.cards              enable row level security;
alter table public.permissions        enable row level security;
alter table public.role_permissions   enable row level security;
alter table public.member_permissions enable row level security;

grant select on public.cards              to authenticated;
grant select on public.permissions        to authenticated;
grant select on public.role_permissions   to authenticated;
grant select on public.member_permissions to authenticated;
-- Escrituras de cards se manejan vía RPC (Fase 1 · siguiente bloque).
-- role_permissions y member_permissions escriben vía RPC específico
-- (roles.manage). Aquí se conceden sólo lecturas globales.

-- cards: miembros de la org pueden leer.
create policy cards_select on public.cards
  for select to authenticated
  using (public.is_platform_admin() or public.is_org_member(organization_id));

-- permissions: catálogo público (lectura para cualquier authenticated).
create policy permissions_select on public.permissions
  for select to authenticated
  using (true);

-- role_permissions: lectura para cualquier authenticated (plantillas globales).
create policy role_permissions_select on public.role_permissions
  for select to authenticated
  using (true);

-- member_permissions: miembros de la org (a través del miembro afectado).
create policy member_permissions_select on public.member_permissions
  for select to authenticated
  using (
    public.is_platform_admin()
    or exists (
      select 1 from public.organization_members om
      where om.id = organization_member_id
        and public.is_org_member(om.organization_id)
    )
  );

-- 9. Backfill: 1 card por membership existente -------------------------------
-- Reutiliza el token público del membership. El card_number se genera con un
-- prefijo `LEG-` (legacy) + un contador por org basado en el orden de creación
-- para no chocar con las secuencias que definirá la app.
with numbered as (
  select
    m.id,
    m.organization_id,
    m.customer_id,
    m.vehicle_id,
    m.public_token_hash,
    m.public_token_prefix,
    m.joined_at,
    m.status,
    m.last_activity_at,
    row_number() over (partition by m.organization_id order by m.joined_at, m.id) as seq
  from public.memberships m
)
insert into public.cards (
  organization_id, customer_id, vehicle_id, membership_id,
  card_number, public_token_hash, public_token_prefix,
  status, created_at, activated_at, last_used_at
)
select
  n.organization_id,
  n.customer_id,
  n.vehicle_id,
  n.id,
  'LEG-' || lpad(n.seq::text, 6, '0'),
  n.public_token_hash,
  n.public_token_prefix,
  case n.status
    when 'active'  then 'active'::public.card_status
    when 'blocked' then 'suspended'::public.card_status
    when 'expired' then 'expired'::public.card_status
  end,
  n.joined_at,
  case when n.status = 'active' then n.joined_at end,
  n.last_activity_at
from numbered n
on conflict (public_token_hash) do nothing;

comment on table public.cards is
  'Tarjeta de cliente frecuente. Un cliente puede tener N cards. `membership_id` conecta con la membresía visit_count existente (opcional). Las proyecciones purchases_count/lifetime_spent_cents se actualizan en la tx de venta (Fase 2).';
comment on table public.permissions is
  'Catálogo estático de permisos granulares (§5 del spec Cliente Frecuente 2.0).';
comment on table public.role_permissions is
  'Plantilla rol → permisos. `role` es TEXT para permitir roles personalizados sin migrar el enum.';
comment on table public.member_permissions is
  'Overrides puntuales por miembro. granted=true concede; granted=false revoca.';

-- ============================================================================
-- down (manual):
--
--   drop policy if exists member_permissions_select on public.member_permissions;
--   drop policy if exists role_permissions_select   on public.role_permissions;
--   drop policy if exists permissions_select        on public.permissions;
--   drop policy if exists cards_select              on public.cards;
--
--   revoke execute on function public.has_permission(uuid, text) from authenticated;
--   drop function if exists public.has_permission(uuid, text);
--
--   drop index if exists public.audit_logs_sale_id_idx;
--   drop index if exists public.audit_logs_card_id_idx;
--   alter table public.audit_logs drop column if exists reason;
--   alter table public.audit_logs drop column if exists sale_id;
--   alter table public.audit_logs drop column if exists card_id;
--
--   drop table if exists public.member_permissions;
--   drop table if exists public.role_permissions;
--   drop table if exists public.permissions;
--
--   drop index if exists public.customers_org_email_unique;
--   drop index if exists public.customers_org_national_id_unique;
--   alter table public.customers drop column if exists registered_branch_id;
--   alter table public.customers drop column if exists registered_by;
--   alter table public.customers drop column if exists birthdate;
--   alter table public.customers drop column if exists national_id;
--
--   drop table if exists public.cards;
--   drop type  if exists public.card_status;
--
--   -- No se pueden quitar valores de un enum en PostgreSQL. Para revertir
--   -- los valores agregados a public.member_role hay que recrear el tipo.
-- ============================================================================
