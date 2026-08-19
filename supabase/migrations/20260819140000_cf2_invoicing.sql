-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 3 · Facturación electrónica CR + POS externo
--
-- Objetivo:
--   1. Añadir configuración de proveedor de facturación por organización.
--   2. Extender `invoices` con el ciclo de vida de firma electrónica
--      (queued → signing → signed | failed | rejected).
--   3. Habilitar el endpoint /api/pos/sales con secreto HMAC por
--      organización, guardando el hash del secreto (no el secreto en claro).
--
-- Hacienda CR (envío + firma XML) llega en el bloque siguiente como
-- integración concreta con un proveedor comercial; este archivo deja toda la
-- infraestructura de datos y estados para que la integración se conecte sin
-- migrar datos.
-- ============================================================================

-- 1. Enums --------------------------------------------------------------------
create type public.invoice_signature_state as enum (
  'not_required',   -- factura interna: no requiere firma fiscal
  'queued',         -- pendiente de firmar (fila lista para el worker)
  'signing',        -- worker tomó la fila; nadie más la debe tocar
  'signed',         -- Hacienda / proveedor aceptó
  'failed',         -- reintento posible (error transitorio)
  'rejected'        -- Hacienda rechazó definitivamente (motivo persistido)
);

-- 2. invoicing_settings ------------------------------------------------------
create table public.invoicing_settings (
  organization_id   uuid primary key references public.organizations(id) on delete cascade,
  provider          public.invoice_provider not null default 'internal',
  environment       text not null default 'sandbox' check (environment in ('sandbox','production')),
  legal_name        text,                  -- razón social del emisor
  tax_id            text,                  -- cédula jurídica
  api_base_url      text,                  -- endpoint del proveedor (Alegra, etc.)
  api_credentials   jsonb,                 -- referencia a secret manager, NO el secreto en claro
  -- Firma HMAC para /api/pos/sales: guardamos SHA-256 del secreto.
  pos_secret_hash   text,
  pos_secret_prefix text,                  -- prefijo no-secreto para diagnóstico
  pos_enabled       boolean not null default false,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);
alter table public.invoicing_settings enable row level security;
grant select on public.invoicing_settings to authenticated;

create policy invoicing_settings_select on public.invoicing_settings
  for select to authenticated
  using (public.is_platform_admin()
      or (public.is_org_member(organization_id)
          and public.has_permission(organization_id, 'settings.manage')));

create trigger set_updated_at before update on public.invoicing_settings
  for each row execute function public.set_updated_at();

-- 3. Extensión de invoices con ciclo de vida de firma ------------------------
alter table public.invoices
  add column if not exists signature_state public.invoice_signature_state
    not null default 'not_required';
alter table public.invoices
  add column if not exists provider_reference text;  -- id devuelto por el proveedor
alter table public.invoices
  add column if not exists error_message text;
alter table public.invoices
  add column if not exists attempted_at timestamptz;

-- Índice para el worker (elige queued más antiguas).
create index if not exists invoices_signature_queue_idx
  on public.invoices (organization_id, signature_state, emitted_at)
  where signature_state in ('queued','failed');

-- 4. RPCs de configuración ---------------------------------------------------
-- Rota el secreto HMAC del POS. La app calcula el token y hash y solo persiste
-- el hash. El plaintext se muestra al usuario una vez y no vuelve a exponerse.
create or replace function public.invoicing_set_pos_secret(
  p_organization_id uuid,
  p_secret_hash     text,
  p_secret_prefix   text,
  p_enabled         boolean
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
begin
  if not public.has_permission(p_organization_id, 'settings.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  insert into public.invoicing_settings (organization_id, pos_secret_hash, pos_secret_prefix, pos_enabled)
    values (p_organization_id, p_secret_hash, p_secret_prefix, p_enabled)
    on conflict (organization_id) do update
      set pos_secret_hash = excluded.pos_secret_hash,
          pos_secret_prefix = excluded.pos_secret_prefix,
          pos_enabled = excluded.pos_enabled;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (p_organization_id, auth.uid(), 'invoicing.set_pos_secret',
     'organization', p_organization_id,
     jsonb_build_object('enabled', p_enabled, 'prefix', p_secret_prefix));

  return jsonb_build_object('ok', true);
end;
$$;
revoke all on function public.invoicing_set_pos_secret(uuid, text, text, boolean) from public;
grant execute on function public.invoicing_set_pos_secret(uuid, text, text, boolean) to authenticated;

-- Configuración del proveedor de facturación (provider + credenciales).
create or replace function public.invoicing_set_provider(
  p_organization_id uuid,
  p_provider        public.invoice_provider,
  p_environment     text,
  p_legal_name      text,
  p_tax_id          text,
  p_api_base_url    text,
  p_api_credentials jsonb
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
begin
  if not public.has_permission(p_organization_id, 'settings.manage') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if p_environment is not null and p_environment not in ('sandbox','production') then
    raise exception 'invalid_environment' using errcode = 'P0001';
  end if;

  insert into public.invoicing_settings
    (organization_id, provider, environment, legal_name, tax_id, api_base_url, api_credentials)
  values
    (p_organization_id, p_provider, coalesce(p_environment,'sandbox'),
     p_legal_name, p_tax_id, p_api_base_url, p_api_credentials)
  on conflict (organization_id) do update
    set provider = excluded.provider,
        environment = coalesce(excluded.environment, public.invoicing_settings.environment),
        legal_name = coalesce(excluded.legal_name, public.invoicing_settings.legal_name),
        tax_id = coalesce(excluded.tax_id, public.invoicing_settings.tax_id),
        api_base_url = coalesce(excluded.api_base_url, public.invoicing_settings.api_base_url),
        api_credentials = coalesce(excluded.api_credentials, public.invoicing_settings.api_credentials);

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, after_data)
  values
    (p_organization_id, auth.uid(), 'invoicing.set_provider',
     'organization', p_organization_id,
     jsonb_build_object('provider', p_provider, 'environment', p_environment));

  return jsonb_build_object('ok', true);
end;
$$;
revoke all on function public.invoicing_set_provider(uuid, public.invoice_provider, text, text, text, text, jsonb) from public;
grant execute on function public.invoicing_set_provider(uuid, public.invoice_provider, text, text, text, text, jsonb) to authenticated;

-- ----------------------------------------------------------------------------
-- invoice_signature_advance — transición controlada del ciclo de firma.
-- Cualquier worker (function/edge) que procese la cola llama a esta función.
-- No es SECURITY DEFINER accesible desde authenticated; solo service role.
-- ----------------------------------------------------------------------------
create or replace function public.invoice_signature_advance(
  p_invoice_id uuid,
  p_next_state public.invoice_signature_state,
  p_reference  text default null,
  p_error      text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org       uuid;
  v_prev      public.invoice_signature_state;
  v_now       timestamptz := now();
begin
  -- Solo el service role (superusuario) o un platform admin pueden avanzar el
  -- estado de firma. No se expone a authenticated.
  if not public.is_platform_admin() then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  select organization_id, signature_state into v_org, v_prev
    from public.invoices where id = p_invoice_id;
  if v_org is null then
    raise exception 'invoice_not_found' using errcode = 'P0002';
  end if;

  update public.invoices
    set signature_state = p_next_state,
        provider_reference = coalesce(p_reference, provider_reference),
        error_message = case
          when p_next_state in ('failed','rejected') then p_error
          else null
        end,
        signed_at = case when p_next_state = 'signed' then v_now else signed_at end,
        attempted_at = v_now
    where id = p_invoice_id;

  insert into public.invoice_events
    (invoice_id, organization_id, event, actor_user_id, reason, metadata)
  values
    (p_invoice_id, v_org, 'signature.' || p_next_state::text, auth.uid(), p_error,
     jsonb_build_object('from', v_prev, 'to', p_next_state, 'reference', p_reference));

  return jsonb_build_object('ok', true);
end;
$$;
revoke all on function public.invoice_signature_advance(uuid, public.invoice_signature_state, text, text) from public;
-- Sin grant a authenticated: solo service role / platform admin.

comment on table public.invoicing_settings is
  'Configuración de facturación por organización: proveedor, credenciales (referencia a vault) y secreto HMAC para el endpoint POS.';
comment on column public.invoices.signature_state is
  'Ciclo de vida de la firma electrónica. `not_required` para provider=internal.';

-- ============================================================================
-- down (manual):
--   drop function if exists public.invoice_signature_advance(uuid, public.invoice_signature_state, text, text);
--   drop function if exists public.invoicing_set_provider(uuid, public.invoice_provider, text, text, text, text, jsonb);
--   drop function if exists public.invoicing_set_pos_secret(uuid, text, text, boolean);
--   drop index    if exists public.invoices_signature_queue_idx;
--   alter table public.invoices drop column if exists attempted_at;
--   alter table public.invoices drop column if exists error_message;
--   alter table public.invoices drop column if exists provider_reference;
--   alter table public.invoices drop column if exists signature_state;
--   drop policy if exists invoicing_settings_select on public.invoicing_settings;
--   drop table  if exists public.invoicing_settings;
--   drop type   if exists public.invoice_signature_state;
-- ============================================================================
