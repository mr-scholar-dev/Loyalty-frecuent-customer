-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 4 · Motor de beneficios configurable
--
-- Objetivo:
--   * Definir reglas de beneficios por organización (puntos por monto,
--     bonos por número de compras, tiers, bonos por producto, cumpleaños).
--   * Catálogo de recompensas configurables por org.
--   * Motor `benefit_engine_run(sale_id)` que evalúa TODAS las reglas
--     activas al momento de una venta y escribe eventos en el ledger
--     (`loyalty_events`) atados a esa venta vía `source_sale_id`.
--
-- Notas:
--   * Todos los cálculos ocurren dentro de la misma transacción que la
--     venta — `sale_create` invoca al engine al final.
--   * El engine es aditivo: nunca borra eventos. Cuando `sale_void` corre,
--     ya cuenta los eventos con `source_sale_id = venta`; ahora los
--     revierte insertando eventos inversos (delta negativo).
--   * Los parámetros de las reglas viven en `params jsonb` para que
--     agregar un nuevo tipo de regla no rompa el esquema.
-- ============================================================================

-- 1. Enum de tipos de regla ---------------------------------------------------
create type public.benefit_rule_type as enum (
  'points_per_amount',   -- p_amount_cents_per_point (ej. 100000 = 1 pto por ₡1000)
  'visits_per_reward',   -- p_visits_required, p_reward_quantity
  'tier',                -- p_tier_thresholds jsonb [{ tier, min_spent_cents }]
  'product_bonus',       -- p_product_refs text[], p_bonus_points
  'birthday_bonus'       -- p_bonus_points (aplica el día de cumpleaños)
);

create type public.benefit_rule_status as enum ('draft','active','inactive');

-- 2. benefit_rules ------------------------------------------------------------
create table public.benefit_rules (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  name            text not null,
  description     text,
  rule_type       public.benefit_rule_type not null,
  params          jsonb not null default '{}'::jsonb,
  priority        integer not null default 100,
  status          public.benefit_rule_status not null default 'draft',
  starts_at       timestamptz,
  ends_at         timestamptz,
  created_by      uuid references auth.users(id) on delete set null,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  check (ends_at is null or starts_at is null or ends_at > starts_at)
);
create index benefit_rules_organization_id_idx on public.benefit_rules (organization_id);
create index benefit_rules_active_idx on public.benefit_rules (organization_id, status)
  where status = 'active';
create trigger set_updated_at before update on public.benefit_rules
  for each row execute function public.set_updated_at();

-- 3. reward_catalog -----------------------------------------------------------
create table public.reward_catalog (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  name            text not null,
  description     text,
  cost_points     integer not null check (cost_points >= 0),
  stock           integer,                -- null = ilimitado
  active          boolean not null default true,
  metadata        jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);
create index reward_catalog_organization_id_idx on public.reward_catalog (organization_id);
create trigger set_updated_at before update on public.reward_catalog
  for each row execute function public.set_updated_at();

alter table public.benefit_rules  enable row level security;
alter table public.reward_catalog enable row level security;
grant select on public.benefit_rules, public.reward_catalog to authenticated;

create policy benefit_rules_select on public.benefit_rules
  for select to authenticated
  using (public.is_platform_admin() or public.is_org_member(organization_id));

create policy reward_catalog_select on public.reward_catalog
  for select to authenticated
  using (public.is_platform_admin() or public.is_org_member(organization_id));

-- 4. RPC benefit_rule_upsert / delete / set_status ----------------------------
create or replace function public.benefit_rule_upsert(
  p_organization_id uuid,
  p_id              uuid,
  p_name            text,
  p_description     text,
  p_rule_type       public.benefit_rule_type,
  p_params          jsonb,
  p_priority        int,
  p_status          public.benefit_rule_status,
  p_starts_at       timestamptz,
  p_ends_at         timestamptz
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
begin
  if not public.has_permission(p_organization_id, 'program.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  if p_id is null then
    insert into public.benefit_rules
      (organization_id, name, description, rule_type, params, priority, status, starts_at, ends_at, created_by)
    values
      (p_organization_id, p_name, p_description, p_rule_type, coalesce(p_params, '{}'::jsonb),
       coalesce(p_priority, 100), coalesce(p_status, 'draft'), p_starts_at, p_ends_at, auth.uid())
    returning id into v_id;
  else
    update public.benefit_rules
      set name = p_name,
          description = p_description,
          rule_type = p_rule_type,
          params = coalesce(p_params, params),
          priority = coalesce(p_priority, priority),
          status = coalesce(p_status, status),
          starts_at = p_starts_at,
          ends_at = p_ends_at
      where id = p_id and organization_id = p_organization_id
    returning id into v_id;
    if v_id is null then
      raise exception 'rule_not_found' using errcode = 'P0002';
    end if;
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (p_organization_id, auth.uid(), 'benefit_rule.upsert', 'benefit_rule', v_id,
     jsonb_build_object('name', p_name, 'rule_type', p_rule_type, 'status', p_status));

  return jsonb_build_object('ok', true, 'id', v_id);
end;
$$;
revoke all on function public.benefit_rule_upsert(uuid, uuid, text, text, public.benefit_rule_type, jsonb, int, public.benefit_rule_status, timestamptz, timestamptz) from public;
grant execute on function public.benefit_rule_upsert(uuid, uuid, text, text, public.benefit_rule_type, jsonb, int, public.benefit_rule_status, timestamptz, timestamptz) to authenticated;

create or replace function public.reward_catalog_upsert(
  p_organization_id uuid,
  p_id              uuid,
  p_name            text,
  p_description     text,
  p_cost_points     int,
  p_stock           int,
  p_active          boolean
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
begin
  if not public.has_permission(p_organization_id, 'program.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  if p_id is null then
    insert into public.reward_catalog
      (organization_id, name, description, cost_points, stock, active)
    values (p_organization_id, p_name, p_description, p_cost_points, p_stock, coalesce(p_active, true))
    returning id into v_id;
  else
    update public.reward_catalog
      set name = p_name,
          description = p_description,
          cost_points = p_cost_points,
          stock = p_stock,
          active = coalesce(p_active, active)
      where id = p_id and organization_id = p_organization_id
    returning id into v_id;
    if v_id is null then
      raise exception 'reward_not_found' using errcode = 'P0002';
    end if;
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (p_organization_id, auth.uid(), 'reward_catalog.upsert', 'reward', v_id,
     jsonb_build_object('name', p_name, 'cost_points', p_cost_points, 'active', p_active));

  return jsonb_build_object('ok', true, 'id', v_id);
end;
$$;
revoke all on function public.reward_catalog_upsert(uuid, uuid, text, text, int, int, boolean) from public;
grant execute on function public.reward_catalog_upsert(uuid, uuid, text, text, int, int, boolean) to authenticated;

-- ----------------------------------------------------------------------------
-- benefit_engine_run — evalúa las reglas activas de la organización sobre una
-- venta específica. Escribe eventos en `loyalty_events` con
-- `source_sale_id` = venta, para que `sale_void` pueda revertirlos.
--
-- Reglas soportadas en Fase 4:
--   * points_per_amount → puntos = floor(total_cents / params.amount_cents_per_point)
--   * visits_per_reward → +1 visita si params.include_all=true o si algún item
--                          coincide con params.product_refs[].
--   * product_bonus     → +params.bonus_points por cada item cuyo product_ref
--                          esté en params.product_refs[].
--   * birthday_bonus    → +params.bonus_points si hoy coincide con customer.birthdate.
--   * tier              → NO escribe evento; recalcula cards.tier según el
--                          lifetime_spent_cents actualizado.
--
-- No es SECURITY DEFINER accesible desde authenticated: se invoca desde
-- `sale_create` (que sí lo es). El grant queda para service role.
-- ----------------------------------------------------------------------------
create or replace function public.benefit_engine_run(p_sale_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_sale         public.sales%rowtype;
  v_rule         public.benefit_rules%rowtype;
  v_customer     public.customers%rowtype;
  v_card_id      uuid;
  v_events       int := 0;
  v_points       bigint;
  v_bonus        bigint;
  v_item_count   int;
  v_matches_prod boolean;
  v_today        date := (now() at time zone 'America/Costa_Rica')::date;
  v_new_tier     text;
  v_lifetime     bigint;
  v_tier_json    jsonb;
  v_tier_row     jsonb;
begin
  select * into v_sale from public.sales where id = p_sale_id;
  if not found or v_sale.status <> 'completed' then
    return jsonb_build_object('ok', true, 'events', 0);
  end if;
  v_card_id := v_sale.card_id;
  if v_sale.customer_id is not null then
    select * into v_customer from public.customers where id = v_sale.customer_id;
  end if;

  for v_rule in
    select * from public.benefit_rules
      where organization_id = v_sale.organization_id
        and status = 'active'
        and (starts_at is null or starts_at <= v_sale.created_at)
        and (ends_at   is null or ends_at   >  v_sale.created_at)
      order by priority
  loop
    if v_rule.rule_type = 'points_per_amount' then
      v_points := (v_sale.total_cents /
        greatest(coalesce((v_rule.params->>'amount_cents_per_point')::bigint, 100000), 1))::bigint;
      if v_points > 0 and v_sale.card_id is not null then
        insert into public.loyalty_events
          (organization_id, membership_id, branch_id, event_type, points_delta,
           source_sale_id, performed_by, notes, metadata)
        select
          v_sale.organization_id, c.membership_id, v_sale.branch_id,
          'manual_adjustment'::public.loyalty_event_type, v_points,
          p_sale_id, auth.uid(),
          format('Regla %s', v_rule.name),
          jsonb_build_object('rule_id', v_rule.id, 'kind', 'points_per_amount')
        from public.cards c
        where c.id = v_sale.card_id and c.membership_id is not null;
        v_events := v_events + 1;
      end if;

    elsif v_rule.rule_type = 'visits_per_reward' then
      if v_sale.card_id is not null then
        v_matches_prod := coalesce((v_rule.params->>'include_all')::boolean, true);
        if not v_matches_prod and jsonb_typeof(v_rule.params->'product_refs') = 'array' then
          select exists (
            select 1 from public.sale_items si
            where si.sale_id = p_sale_id
              and si.product_ref = any (
                array(select jsonb_array_elements_text(v_rule.params->'product_refs')))
          ) into v_matches_prod;
        end if;
        if v_matches_prod then
          insert into public.loyalty_events
            (organization_id, membership_id, branch_id, event_type, points_delta,
             source_sale_id, performed_by, notes, metadata)
          select
            v_sale.organization_id, c.membership_id, v_sale.branch_id,
            'visit_earned'::public.loyalty_event_type, 1,
            p_sale_id, auth.uid(),
            format('Regla %s', v_rule.name),
            jsonb_build_object('rule_id', v_rule.id, 'kind', 'visits_per_reward')
          from public.cards c
          where c.id = v_sale.card_id and c.membership_id is not null;
          v_events := v_events + 1;
        end if;
      end if;

    elsif v_rule.rule_type = 'product_bonus' then
      if v_sale.card_id is not null and jsonb_typeof(v_rule.params->'product_refs') = 'array' then
        v_bonus := coalesce((v_rule.params->>'bonus_points')::bigint, 0);
        select count(*)::int into v_item_count
          from public.sale_items
          where sale_id = p_sale_id
            and product_ref = any (
              array(select jsonb_array_elements_text(v_rule.params->'product_refs')));
        if v_bonus > 0 and v_item_count > 0 then
          insert into public.loyalty_events
            (organization_id, membership_id, branch_id, event_type, points_delta,
             source_sale_id, performed_by, notes, metadata)
          select
            v_sale.organization_id, c.membership_id, v_sale.branch_id,
            'manual_adjustment'::public.loyalty_event_type, v_bonus * v_item_count,
            p_sale_id, auth.uid(),
            format('Regla %s (%s items)', v_rule.name, v_item_count),
            jsonb_build_object('rule_id', v_rule.id, 'kind', 'product_bonus', 'items', v_item_count)
          from public.cards c
          where c.id = v_sale.card_id and c.membership_id is not null;
          v_events := v_events + 1;
        end if;
      end if;

    elsif v_rule.rule_type = 'birthday_bonus' then
      if v_customer.birthdate is not null
         and extract(month from v_customer.birthdate) = extract(month from v_today)
         and extract(day   from v_customer.birthdate) = extract(day   from v_today)
         and v_sale.card_id is not null then
        v_bonus := coalesce((v_rule.params->>'bonus_points')::bigint, 0);
        if v_bonus > 0 then
          insert into public.loyalty_events
            (organization_id, membership_id, branch_id, event_type, points_delta,
             source_sale_id, performed_by, notes, metadata)
          select
            v_sale.organization_id, c.membership_id, v_sale.branch_id,
            'manual_adjustment'::public.loyalty_event_type, v_bonus,
            p_sale_id, auth.uid(),
            format('Regla %s (cumpleaños)', v_rule.name),
            jsonb_build_object('rule_id', v_rule.id, 'kind', 'birthday_bonus')
          from public.cards c
          where c.id = v_sale.card_id and c.membership_id is not null;
          v_events := v_events + 1;
        end if;
      end if;

    elsif v_rule.rule_type = 'tier' and v_sale.card_id is not null then
      select lifetime_spent_cents into v_lifetime
        from public.cards where id = v_sale.card_id;
      v_new_tier := null;
      v_tier_json := v_rule.params->'thresholds';
      if jsonb_typeof(v_tier_json) = 'array' then
        for v_tier_row in select * from jsonb_array_elements(v_tier_json) loop
          if v_lifetime >= coalesce((v_tier_row->>'min_spent_cents')::bigint, 0) then
            v_new_tier := v_tier_row->>'tier';
          end if;
        end loop;
      end if;
      if v_new_tier is not null then
        update public.cards set tier = v_new_tier where id = v_sale.card_id;
      end if;
    end if;
  end loop;

  return jsonb_build_object('ok', true, 'events', v_events);
end;
$$;
revoke all on function public.benefit_engine_run(uuid) from public;
-- Sin grant a authenticated: solo se llama desde sale_create y desde service role.

comment on table public.benefit_rules is
  'Reglas configurables del programa (§4 Cliente Frecuente 2.0). params jsonb aísla los tipos de regla del esquema.';
comment on function public.benefit_engine_run(uuid) is
  'Aplica las reglas activas sobre una venta. Escribe eventos con source_sale_id para que sale_void los pueda revertir.';

-- ============================================================================
-- down (manual):
--   drop function if exists public.benefit_engine_run(uuid);
--   drop function if exists public.reward_catalog_upsert(uuid, uuid, text, text, int, int, boolean);
--   drop function if exists public.benefit_rule_upsert(uuid, uuid, text, text, public.benefit_rule_type, jsonb, int, public.benefit_rule_status, timestamptz, timestamptz);
--   drop policy if exists reward_catalog_select on public.reward_catalog;
--   drop policy if exists benefit_rules_select  on public.benefit_rules;
--   drop table  if exists public.reward_catalog;
--   drop table  if exists public.benefit_rules;
--   drop type   if exists public.benefit_rule_status;
--   drop type   if exists public.benefit_rule_type;
-- ============================================================================
