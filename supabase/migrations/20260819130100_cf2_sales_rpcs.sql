-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 2 · RPCs transaccionales de ventas y facturas
--
-- Todas las mutaciones sobre sales/sale_items/payments/invoices pasan por
-- funciones SECURITY DEFINER que verifican permisos con has_permission,
-- validan los totales, actualizan proyecciones (cards.purchases_count,
-- cards.lifetime_spent_cents, cards.last_used_at) y escriben auditoría en la
-- misma transacción.
--
-- Idempotencia: sale_create acepta `p_idempotency_key`; si ya existe una
-- venta con ese key para la org, se devuelve el sale_id existente en vez de
-- crear una nueva (§12).
--
-- Notas:
--   * Las líneas y los pagos se pasan como JSONB para mantener la firma del
--     RPC estable. El servidor valida cada campo antes de insertar.
--   * El total se recalcula server-side y se compara con p_total_cents; una
--     discrepancia rechaza la venta.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- next_invoice_folio: reserva atómicamente el siguiente folio interno.
-- ----------------------------------------------------------------------------
create or replace function public.next_invoice_folio(p_org uuid)
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  v_next bigint;
begin
  insert into public.invoice_folio_counters (organization_id, next_value)
    values (p_org, 2)
  on conflict (organization_id) do update
    set next_value = public.invoice_folio_counters.next_value + 1
    returning public.invoice_folio_counters.next_value - 1 into v_next;
  return 'FE-' || lpad(v_next::text, 8, '0');
end;
$$;
revoke all on function public.next_invoice_folio(uuid) from public;

-- ----------------------------------------------------------------------------
-- sale_create — crea la venta con sus líneas y pagos, actualiza la tarjeta
-- si el cliente frecuente está identificado, y opcionalmente emite factura
-- interna cuando `p_emit_invoice=true`.
--
-- p_items: jsonb array [{ name, quantity, unit_price_cents, tax_rate_bps?,
--                         product_ref? }]
-- p_payments: jsonb array [{ method, amount_cents, reference? }]
--
-- Devuelve: { ok, sale_id, invoice_id?, folio? }
-- ----------------------------------------------------------------------------
create or replace function public.sale_create(
  p_organization_id uuid,
  p_items           jsonb,
  p_payments        jsonb,
  p_total_cents     bigint,
  p_tax_cents       bigint      default 0,
  p_discount_cents  bigint      default 0,
  p_customer_id     uuid        default null,
  p_card_id         uuid        default null,
  p_branch_id       uuid        default null,
  p_currency        text        default 'CRC',
  p_notes           text        default null,
  p_external_folio  text        default null,
  p_idempotency_key text        default null,
  p_emit_invoice    boolean     default true
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_sale_id       uuid;
  v_existing      uuid;
  v_invoice_id    uuid;
  v_folio         text;
  v_computed_sub  bigint := 0;
  v_computed_pay  bigint := 0;
  v_item          jsonb;
  v_payment       jsonb;
  v_position      int    := 0;
  v_card_org      uuid;
  v_customer_org  uuid;
begin
  if not public.has_permission(p_organization_id, 'sale.create') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

  -- Idempotencia: si ya existe una venta con esta llave, la devuelvo.
  if p_idempotency_key is not null then
    select id into v_existing
      from public.sales
      where organization_id = p_organization_id
        and idempotency_key = p_idempotency_key;
    if v_existing is not null then
      return jsonb_build_object('ok', true, 'sale_id', v_existing, 'idempotent', true);
    end if;
  end if;

  if jsonb_typeof(p_items) <> 'array' or jsonb_array_length(p_items) = 0 then
    raise exception 'items_required' using errcode = 'P0001';
  end if;
  if jsonb_typeof(p_payments) <> 'array' or jsonb_array_length(p_payments) = 0 then
    raise exception 'payments_required' using errcode = 'P0001';
  end if;

  if p_card_id is not null then
    select organization_id into v_card_org from public.cards where id = p_card_id;
    if v_card_org is null then
      raise exception 'card_not_found' using errcode = 'P0002';
    end if;
    if v_card_org <> p_organization_id then
      raise exception 'org_mismatch' using errcode = 'P0001';
    end if;
  end if;
  if p_customer_id is not null then
    select organization_id into v_customer_org
      from public.customers where id = p_customer_id;
    if v_customer_org is null then
      raise exception 'customer_not_found' using errcode = 'P0002';
    end if;
    if v_customer_org <> p_organization_id then
      raise exception 'org_mismatch' using errcode = 'P0001';
    end if;
  end if;
  if p_branch_id is not null and not exists (
    select 1 from public.branches
    where id = p_branch_id and organization_id = p_organization_id
  ) then
    raise exception 'invalid_branch' using errcode = 'P0001';
  end if;

  -- Sumar líneas (subtotal) para validar el total pasado.
  for v_item in select * from jsonb_array_elements(p_items) loop
    v_computed_sub := v_computed_sub +
      ((v_item->>'quantity')::numeric * (v_item->>'unit_price_cents')::bigint)::bigint;
  end loop;

  if (v_computed_sub + coalesce(p_tax_cents, 0) - coalesce(p_discount_cents, 0)) <> p_total_cents then
    raise exception 'total_mismatch' using errcode = 'P0001';
  end if;

  -- Sumar pagos y validar contra el total.
  for v_payment in select * from jsonb_array_elements(p_payments) loop
    v_computed_pay := v_computed_pay + (v_payment->>'amount_cents')::bigint;
  end loop;
  if v_computed_pay <> p_total_cents then
    raise exception 'payments_total_mismatch' using errcode = 'P0001';
  end if;

  -- Insertar la venta.
  insert into public.sales (
    organization_id, branch_id, customer_id, card_id, cashier_id,
    currency, subtotal_cents, tax_cents, discount_cents, total_cents,
    status, external_folio, idempotency_key, notes
  ) values (
    p_organization_id, p_branch_id, p_customer_id, p_card_id, auth.uid(),
    coalesce(p_currency, 'CRC'), v_computed_sub, coalesce(p_tax_cents, 0),
    coalesce(p_discount_cents, 0), p_total_cents,
    'completed', p_external_folio, p_idempotency_key, p_notes
  )
  returning id into v_sale_id;

  -- Líneas.
  for v_item in select * from jsonb_array_elements(p_items) loop
    insert into public.sale_items (
      sale_id, organization_id, position, name, product_ref,
      quantity, unit_price_cents, line_total_cents, tax_rate_bps
    ) values (
      v_sale_id, p_organization_id, v_position,
      v_item->>'name', v_item->>'product_ref',
      (v_item->>'quantity')::numeric,
      (v_item->>'unit_price_cents')::bigint,
      ((v_item->>'quantity')::numeric * (v_item->>'unit_price_cents')::bigint)::bigint,
      coalesce((v_item->>'tax_rate_bps')::int, 0)
    );
    v_position := v_position + 1;
  end loop;

  -- Pagos.
  for v_payment in select * from jsonb_array_elements(p_payments) loop
    insert into public.payments (sale_id, organization_id, method, amount_cents, reference)
    values (
      v_sale_id, p_organization_id,
      (v_payment->>'method')::public.payment_method,
      (v_payment->>'amount_cents')::bigint,
      v_payment->>'reference'
    );
  end loop;

  -- Proyecciones sobre la tarjeta.
  if p_card_id is not null then
    update public.cards
      set purchases_count = purchases_count + 1,
          lifetime_spent_cents = lifetime_spent_cents + p_total_cents,
          last_used_at = now()
      where id = p_card_id;
  end if;

  -- Auditoría.
  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, sale_id, after_data)
  values
    (p_organization_id, auth.uid(), 'sale.create', 'sale', v_sale_id,
     p_card_id, v_sale_id,
     jsonb_build_object('total_cents', p_total_cents, 'items', jsonb_array_length(p_items)));

  -- Factura interna inmediata (si se pidió).
  if p_emit_invoice then
    v_folio := public.next_invoice_folio(p_organization_id);
    insert into public.invoices (sale_id, organization_id, provider, folio, status, emitted_at)
    values (v_sale_id, p_organization_id, 'internal', v_folio, 'issued', now())
    returning id into v_invoice_id;

    insert into public.invoice_events (invoice_id, organization_id, event, actor_user_id)
    values (v_invoice_id, p_organization_id, 'issued', auth.uid());

    insert into public.audit_logs
      (organization_id, actor_user_id, action, entity_type, entity_id, sale_id, after_data)
    values
      (p_organization_id, auth.uid(), 'invoice.emit', 'invoice', v_invoice_id, v_sale_id,
       jsonb_build_object('folio', v_folio, 'provider', 'internal'));
  end if;

  return jsonb_build_object(
    'ok', true,
    'sale_id', v_sale_id,
    'invoice_id', v_invoice_id,
    'folio', v_folio
  );
end;
$$;

revoke all on function public.sale_create(
  uuid, jsonb, jsonb, bigint, bigint, bigint, uuid, uuid, uuid, text, text, text, text, boolean
) from public;
grant execute on function public.sale_create(
  uuid, jsonb, jsonb, bigint, bigint, bigint, uuid, uuid, uuid, text, text, text, text, boolean
) to authenticated;

-- ----------------------------------------------------------------------------
-- sale_void — anula una venta y revierte:
--   * la factura asociada (invoices.status = voided)
--   * cualquier loyalty_event que tenga source_sale_id = esta venta
--   * las proyecciones sobre cards
-- Requiere `sale.void`. `p_reason` obligatorio.
-- ----------------------------------------------------------------------------
create or replace function public.sale_void(
  p_sale_id uuid,
  p_reason  text
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_sale       public.sales%rowtype;
  v_invoice_id uuid;
  v_reversed_loyalty int := 0;
begin
  select * into v_sale from public.sales where id = p_sale_id;
  if not found then
    raise exception 'sale_not_found' using errcode = 'P0002';
  end if;
  if not public.has_permission(v_sale.organization_id, 'sale.void') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if coalesce(trim(p_reason), '') = '' then
    raise exception 'reason_required' using errcode = 'P0001';
  end if;
  if v_sale.status = 'voided' then
    raise exception 'already_voided' using errcode = 'P0001';
  end if;

  -- 1. Marcar la venta como voided.
  update public.sales
    set status = 'voided',
        void_reason = p_reason,
        voided_at = now(),
        voided_by = auth.uid()
    where id = p_sale_id;

  -- 2. Anular la factura, si existe.
  select id into v_invoice_id from public.invoices where sale_id = p_sale_id;
  if v_invoice_id is not null then
    update public.invoices
      set status = 'voided',
          void_reason = p_reason,
          voided_at = now(),
          voided_by = auth.uid()
      where id = v_invoice_id;
    insert into public.invoice_events (invoice_id, organization_id, event, actor_user_id, reason)
    values (v_invoice_id, v_sale.organization_id, 'voided', auth.uid(), p_reason);
  end if;

  -- 3. Revertir eventos de fidelidad generados por esta venta. Se escriben
  --    eventos inversos, no se borra nada (ledger append-only).
  --    Se hace en Fase 4 cuando el motor de beneficios exista. Por ahora
  --    solo cuento cuántos habría que revertir (siempre 0 en Fase 2).
  select count(*)::int into v_reversed_loyalty
    from public.loyalty_events where source_sale_id = p_sale_id;

  -- 4. Revertir proyecciones sobre la tarjeta.
  if v_sale.card_id is not null then
    update public.cards
      set purchases_count = greatest(purchases_count - 1, 0),
          lifetime_spent_cents = greatest(lifetime_spent_cents - v_sale.total_cents, 0)
      where id = v_sale.card_id;
  end if;

  -- 5. Auditoría.
  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, sale_id, reason, before_data, after_data)
  values
    (v_sale.organization_id, auth.uid(), 'sale.void', 'sale', p_sale_id,
     v_sale.card_id, p_sale_id, p_reason,
     jsonb_build_object('status', v_sale.status, 'total_cents', v_sale.total_cents),
     jsonb_build_object('status', 'voided', 'reversed_loyalty', v_reversed_loyalty));

  return jsonb_build_object(
    'ok', true,
    'invoice_id', v_invoice_id,
    'reversed_loyalty', v_reversed_loyalty
  );
end;
$$;

revoke all on function public.sale_void(uuid, text) from public;
grant execute on function public.sale_void(uuid, text) to authenticated;

-- ----------------------------------------------------------------------------
-- invoice_emit — emite factura interna sobre una venta existente sin factura.
-- Útil cuando la venta se creó con p_emit_invoice=false o el proveedor externo
-- devuelve el id después.
-- ----------------------------------------------------------------------------
create or replace function public.invoice_emit(
  p_sale_id      uuid,
  p_provider     public.invoice_provider default 'internal',
  p_external_id  text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org        uuid;
  v_status     public.sale_status;
  v_invoice_id uuid;
  v_folio      text;
begin
  select organization_id, status into v_org, v_status
    from public.sales where id = p_sale_id;
  if v_org is null then
    raise exception 'sale_not_found' using errcode = 'P0002';
  end if;
  if not public.has_permission(v_org, 'invoice.emit') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if v_status = 'voided' then
    raise exception 'sale_voided' using errcode = 'P0001';
  end if;
  if exists (select 1 from public.invoices where sale_id = p_sale_id) then
    raise exception 'invoice_exists' using errcode = 'P0001';
  end if;

  v_folio := public.next_invoice_folio(v_org);
  insert into public.invoices (sale_id, organization_id, provider, folio, status, external_id, emitted_at)
  values (p_sale_id, v_org, p_provider, v_folio, 'issued', p_external_id, now())
  returning id into v_invoice_id;

  insert into public.invoice_events (invoice_id, organization_id, event, actor_user_id)
  values (v_invoice_id, v_org, 'issued', auth.uid());

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, sale_id, after_data)
  values
    (v_org, auth.uid(), 'invoice.emit', 'invoice', v_invoice_id, p_sale_id,
     jsonb_build_object('folio', v_folio, 'provider', p_provider));

  return jsonb_build_object('ok', true, 'invoice_id', v_invoice_id, 'folio', v_folio);
end;
$$;

revoke all on function public.invoice_emit(uuid, public.invoice_provider, text) from public;
grant execute on function public.invoice_emit(uuid, public.invoice_provider, text) to authenticated;

-- ----------------------------------------------------------------------------
-- invoice_void — anula una factura ya emitida. La venta puede seguir en
-- status='completed' si el propietario decide reemitir factura después; si se
-- quiere anular todo, se llama primero a `sale_void`.
-- ----------------------------------------------------------------------------
create or replace function public.invoice_void(
  p_invoice_id uuid,
  p_reason     text
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_org    uuid;
  v_status public.invoice_status;
  v_sale   uuid;
begin
  select organization_id, status, sale_id into v_org, v_status, v_sale
    from public.invoices where id = p_invoice_id;
  if v_org is null then
    raise exception 'invoice_not_found' using errcode = 'P0002';
  end if;
  if not public.has_permission(v_org, 'invoice.void') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;
  if coalesce(trim(p_reason), '') = '' then
    raise exception 'reason_required' using errcode = 'P0001';
  end if;
  if v_status = 'voided' then
    raise exception 'already_voided' using errcode = 'P0001';
  end if;

  update public.invoices
    set status = 'voided',
        void_reason = p_reason,
        voided_at = now(),
        voided_by = auth.uid()
    where id = p_invoice_id;

  insert into public.invoice_events (invoice_id, organization_id, event, actor_user_id, reason)
  values (p_invoice_id, v_org, 'voided', auth.uid(), p_reason);

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, sale_id, reason, after_data)
  values
    (v_org, auth.uid(), 'invoice.void', 'invoice', p_invoice_id, v_sale, p_reason,
     jsonb_build_object('status', 'voided'));

  return jsonb_build_object('ok', true);
end;
$$;

revoke all on function public.invoice_void(uuid, text) from public;
grant execute on function public.invoice_void(uuid, text) to authenticated;

-- ============================================================================
-- down (manual):
--   drop function if exists public.invoice_void(uuid, text);
--   drop function if exists public.invoice_emit(uuid, public.invoice_provider, text);
--   drop function if exists public.sale_void(uuid, text);
--   drop function if exists public.sale_create(uuid, jsonb, jsonb, bigint, bigint, bigint, uuid, uuid, uuid, text, text, text, text, boolean);
--   drop function if exists public.next_invoice_folio(uuid);
-- ============================================================================
