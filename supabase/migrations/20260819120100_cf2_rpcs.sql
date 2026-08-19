-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 1 · RPCs transaccionales
--
-- Todas las mutaciones sobre `cards`, permisos de miembro y clientes pasan por
-- funciones SECURITY DEFINER que verifican autorización explícita con
-- `has_permission` y escriben la auditoría en la misma transacción, siguiendo
-- el patrón de admin_rpcs.sql y rpc_loyalty.sql. Ninguna función confía en RLS
-- del cliente para las mutaciones.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Contador secuencial de card_number por organización.
-- No exponible; solo se toca vía la función next_card_number (SECURITY DEFINER).
-- ----------------------------------------------------------------------------
create table public.card_number_counters (
  organization_id uuid primary key references public.organizations(id) on delete cascade,
  next_value      bigint not null default 1
);
alter table public.card_number_counters enable row level security;
-- Sin policies: acceso exclusivo por RPC.

-- ----------------------------------------------------------------------------
-- next_card_number: reserva atómicamente el siguiente número para la org y lo
-- devuelve formateado ("CF-000001"). Usa el ON CONFLICT DO UPDATE con
-- RETURNING para evitar condiciones de carrera.
-- ----------------------------------------------------------------------------
create or replace function public.next_card_number(p_org uuid)
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  v_next bigint;
begin
  insert into public.card_number_counters (organization_id, next_value)
    values (p_org, 2)
  on conflict (organization_id) do update
    set next_value = public.card_number_counters.next_value + 1
    returning public.card_number_counters.next_value - 1 into v_next;
  return 'CF-' || lpad(v_next::text, 6, '0');
end;
$$;

revoke all on function public.next_card_number(uuid) from public;
-- Solo se llama desde otras SECURITY DEFINER (card_create); no se expone a
-- authenticated para evitar reservar números sin crear tarjeta.

-- ----------------------------------------------------------------------------
-- card_create — crea una tarjeta para un cliente existente. El token público
-- se genera en la app (mismo patrón que reissue_membership) y aquí solo se
-- persisten `hash` y `prefix`. `vehicle_id` y `branch_id` son opcionales.
-- Devuelve: { ok, card_id, card_number }.
-- ----------------------------------------------------------------------------
create or replace function public.card_create(
  p_organization_id    uuid,
  p_customer_id        uuid,
  p_public_token_hash  text,
  p_public_token_prefix text,
  p_vehicle_id         uuid default null,
  p_branch_id          uuid default null,
  p_tier               text default null,
  p_expires_at         timestamptz default null,
  p_membership_id      uuid default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_card_id     uuid;
  v_card_number text;
  v_customer_org uuid;
begin
  if not public.has_permission(p_organization_id, 'card.create') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  select organization_id into v_customer_org
    from public.customers where id = p_customer_id;
  if v_customer_org is null then
    raise exception 'customer_not_found' using errcode = 'P0002';
  end if;
  if v_customer_org <> p_organization_id then
    raise exception 'org_mismatch' using errcode = 'P0001';
  end if;

  if p_vehicle_id is not null then
    if not exists (
      select 1 from public.vehicles
      where id = p_vehicle_id and organization_id = p_organization_id
    ) then
      raise exception 'invalid_vehicle' using errcode = 'P0001';
    end if;
  end if;

  if p_branch_id is not null then
    if not exists (
      select 1 from public.branches
      where id = p_branch_id and organization_id = p_organization_id
    ) then
      raise exception 'invalid_branch' using errcode = 'P0001';
    end if;
  end if;

  if p_membership_id is not null then
    if not exists (
      select 1 from public.memberships
      where id = p_membership_id and organization_id = p_organization_id
    ) then
      raise exception 'invalid_membership' using errcode = 'P0001';
    end if;
  end if;

  v_card_number := public.next_card_number(p_organization_id);

  insert into public.cards (
    organization_id, customer_id, vehicle_id, membership_id, branch_id,
    card_number, public_token_hash, public_token_prefix,
    status, activated_at, expires_at, tier, created_by
  )
  values (
    p_organization_id, p_customer_id, p_vehicle_id, p_membership_id, p_branch_id,
    v_card_number, p_public_token_hash, p_public_token_prefix,
    'active', now(), p_expires_at, p_tier, auth.uid()
  )
  returning id into v_card_id;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, after_data)
  values
    (p_organization_id, auth.uid(), 'card.create', 'card', v_card_id, v_card_id,
     jsonb_build_object(
       'card_number', v_card_number,
       'customer_id', p_customer_id,
       'vehicle_id', p_vehicle_id,
       'branch_id', p_branch_id
     ));

  return jsonb_build_object('ok', true, 'card_id', v_card_id, 'card_number', v_card_number);
end;
$$;

revoke all on function public.card_create(uuid, uuid, text, text, uuid, uuid, text, timestamptz, uuid) from public;
grant execute on function public.card_create(uuid, uuid, text, text, uuid, uuid, text, timestamptz, uuid) to authenticated;

-- ----------------------------------------------------------------------------
-- card_set_status — activar / desactivar / suspender / cancelar tarjeta.
-- Chequea el permiso correcto por estado: `card.activate` para reactivar,
-- `card.disable` para el resto. `p_reason` obligatorio salvo reactivación.
-- ----------------------------------------------------------------------------
create or replace function public.card_set_status(
  p_card_id uuid,
  p_status  public.card_status,
  p_reason  text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org         uuid;
  v_prev_status public.card_status;
  v_required    text;
begin
  select organization_id, status into v_org, v_prev_status
    from public.cards where id = p_card_id;
  if v_org is null then
    raise exception 'card_not_found' using errcode = 'P0002';
  end if;

  v_required := case when p_status = 'active' then 'card.activate' else 'card.disable' end;
  if not public.has_permission(v_org, v_required) then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  if p_status <> 'active' and coalesce(trim(p_reason), '') = '' then
    raise exception 'reason_required' using errcode = 'P0001';
  end if;

  update public.cards
    set status = p_status,
        activated_at = case when p_status = 'active' and activated_at is null then now() else activated_at end
    where id = p_card_id;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, reason,
     before_data, after_data)
  values
    (v_org, auth.uid(), 'card.status', 'card', p_card_id, p_card_id, p_reason,
     jsonb_build_object('status', v_prev_status),
     jsonb_build_object('status', p_status));

  return jsonb_build_object('ok', true);
end;
$$;

revoke all on function public.card_set_status(uuid, public.card_status, text) from public;
grant execute on function public.card_set_status(uuid, public.card_status, text) to authenticated;

-- ----------------------------------------------------------------------------
-- card_reissue — mint de nuevo token (revoca el anterior). Hash/prefix vienen
-- de la app con el secreto de servidor. Requiere `card.reissue`.
-- ----------------------------------------------------------------------------
create or replace function public.card_reissue(
  p_card_id uuid,
  p_new_hash text,
  p_new_prefix text,
  p_reason text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org uuid;
begin
  select organization_id into v_org from public.cards where id = p_card_id;
  if v_org is null then
    raise exception 'card_not_found' using errcode = 'P0002';
  end if;
  if not public.has_permission(v_org, 'card.reissue') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  update public.cards
    set public_token_hash = p_new_hash,
        public_token_prefix = p_new_prefix
    where id = p_card_id;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, reason, after_data)
  values
    (v_org, auth.uid(), 'card.reissue', 'card', p_card_id, p_card_id, p_reason,
     jsonb_build_object('note', 'Tarjeta reemitida (token anterior revocado)'));

  return jsonb_build_object('ok', true);
end;
$$;

revoke all on function public.card_reissue(uuid, text, text, text) from public;
grant execute on function public.card_reissue(uuid, text, text, text) to authenticated;

-- ----------------------------------------------------------------------------
-- customer_upsert — dedupe por (cédula ∥ teléfono ∥ email) devolviendo posibles
-- coincidencias cuando `p_force = false`. Cuando `p_force = true` o no hay
-- match, crea el cliente. Los campos que se pasan como NULL no se sobreescriben
-- en un customer existente.
--
-- Retorna:
--   { ok: true, customer_id, created: bool }
--   { ok: false, reason: 'possible_duplicates', matches: [...] }
-- ----------------------------------------------------------------------------
create or replace function public.customer_upsert(
  p_organization_id uuid,
  p_full_name       text,
  p_phone_raw       text,
  p_phone_normalized text,
  p_national_id     text default null,
  p_email           text default null,
  p_birthdate       date default null,
  p_branch_id       uuid default null,
  p_marketing_consent boolean default false,
  p_privacy_consent boolean default true,
  p_force           boolean default false
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_matches   jsonb;
  v_new_id    uuid;
begin
  if not public.has_permission(p_organization_id, 'customer.create') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  if coalesce(trim(p_full_name), '') = '' then
    raise exception 'name_required' using errcode = 'P0001';
  end if;
  if p_phone_normalized is null or trim(p_phone_normalized) = '' then
    raise exception 'phone_required' using errcode = 'P0001';
  end if;
  if not p_privacy_consent then
    raise exception 'privacy_consent_required' using errcode = 'P0001';
  end if;

  -- Buscar posibles duplicados por cédula / teléfono / email (por org).
  select coalesce(jsonb_agg(row_to_json(c)::jsonb), '[]'::jsonb)
    into v_matches
  from (
    select
      c.id,
      c.full_name,
      c.national_id,
      c.phone_normalized,
      c.email,
      case
        when p_national_id is not null and c.national_id = p_national_id then 'national_id'
        when c.phone_normalized = p_phone_normalized then 'phone'
        when p_email is not null and c.email is not null
             and lower(c.email) = lower(p_email) then 'email'
      end as match_field
    from public.customers c
    where c.organization_id = p_organization_id
      and (
        (p_national_id is not null and c.national_id = p_national_id)
        or c.phone_normalized = p_phone_normalized
        or (p_email is not null and c.email is not null
            and lower(c.email) = lower(p_email))
      )
    limit 10
  ) c;

  if jsonb_array_length(v_matches) > 0 and not p_force then
    return jsonb_build_object(
      'ok', false,
      'reason', 'possible_duplicates',
      'matches', v_matches
    );
  end if;

  insert into public.customers (
    organization_id, full_name, phone_raw, phone_normalized, email,
    national_id, birthdate, registered_by, registered_branch_id,
    marketing_consent, privacy_consent_at
  )
  values (
    p_organization_id, p_full_name, p_phone_raw, p_phone_normalized, p_email,
    p_national_id, p_birthdate, auth.uid(), p_branch_id,
    p_marketing_consent,
    case when p_privacy_consent then now() else null end
  )
  returning id into v_new_id;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (p_organization_id, auth.uid(), 'customer.create', 'customer', v_new_id,
     jsonb_build_object('full_name', p_full_name, 'branch_id', p_branch_id));

  return jsonb_build_object('ok', true, 'customer_id', v_new_id, 'created', true);
end;
$$;

revoke all on function public.customer_upsert(
  uuid, text, text, text, text, text, date, uuid, boolean, boolean, boolean
) from public;
grant execute on function public.customer_upsert(
  uuid, text, text, text, text, text, date, uuid, boolean, boolean, boolean
) to authenticated;

-- ----------------------------------------------------------------------------
-- role_permission_set — administrar plantillas de rol. Requiere roles.manage.
-- Rol se recibe como TEXT para permitir plantillas custom.
-- ----------------------------------------------------------------------------
create or replace function public.role_permission_set(
  p_organization_id uuid,
  p_role text,
  p_permission text,
  p_granted boolean
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
begin
  if not public.has_permission(p_organization_id, 'roles.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if not exists (select 1 from public.permissions where slug = p_permission) then
    raise exception 'unknown_permission' using errcode = 'P0001';
  end if;

  if p_granted then
    insert into public.role_permissions (role, permission)
      values (p_role, p_permission)
      on conflict do nothing;
  else
    delete from public.role_permissions
      where role = p_role and permission = p_permission;
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, reason, after_data)
  values
    (p_organization_id, auth.uid(), 'role_permission.set', 'role', null,
     jsonb_build_object('role', p_role, 'permission', p_permission, 'granted', p_granted));

  return jsonb_build_object('ok', true);
end;
$$;

revoke all on function public.role_permission_set(uuid, text, text, boolean) from public;
grant execute on function public.role_permission_set(uuid, text, text, boolean) to authenticated;

-- ----------------------------------------------------------------------------
-- member_permission_set — override puntual por miembro. Requiere roles.manage.
-- ----------------------------------------------------------------------------
create or replace function public.member_permission_set(
  p_organization_member_id uuid,
  p_permission text,
  p_granted boolean,
  p_clear boolean default false
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org uuid;
begin
  select organization_id into v_org
    from public.organization_members where id = p_organization_member_id;
  if v_org is null then
    raise exception 'member_not_found' using errcode = 'P0002';
  end if;
  if not public.has_permission(v_org, 'roles.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if not exists (select 1 from public.permissions where slug = p_permission) then
    raise exception 'unknown_permission' using errcode = 'P0001';
  end if;

  if p_clear then
    delete from public.member_permissions
      where organization_member_id = p_organization_member_id
        and permission = p_permission;
  else
    insert into public.member_permissions
      (organization_member_id, permission, granted, created_by)
    values (p_organization_member_id, p_permission, p_granted, auth.uid())
    on conflict (organization_member_id, permission) do update
      set granted = excluded.granted,
          created_by = excluded.created_by,
          created_at = now();
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (v_org, auth.uid(), 'member_permission.set', 'organization_member',
     p_organization_member_id,
     jsonb_build_object('permission', p_permission, 'granted', p_granted, 'clear', p_clear));

  return jsonb_build_object('ok', true);
end;
$$;

revoke all on function public.member_permission_set(uuid, text, boolean, boolean) from public;
grant execute on function public.member_permission_set(uuid, text, boolean, boolean) to authenticated;

-- ============================================================================
-- down (manual):
--   drop function if exists public.member_permission_set(uuid, text, boolean, boolean);
--   drop function if exists public.role_permission_set(uuid, text, text, boolean);
--   drop function if exists public.customer_upsert(uuid, text, text, text, text, text, date, uuid, boolean, boolean, boolean);
--   drop function if exists public.card_reissue(uuid, text, text, text);
--   drop function if exists public.card_set_status(uuid, public.card_status, text);
--   drop function if exists public.card_create(uuid, uuid, text, text, uuid, uuid, text, timestamptz, uuid);
--   drop function if exists public.next_card_number(uuid);
--   drop table    if exists public.card_number_counters;
-- ============================================================================
