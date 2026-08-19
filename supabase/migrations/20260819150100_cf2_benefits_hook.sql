-- ============================================================================
-- Cliente Frecuente 2.0 · Fase 4 · Hook del motor de beneficios
--
-- Redefine `sale_create` para invocar al `benefit_engine_run(sale_id)` justo
-- antes de retornar. También redefine `sale_void` para revertir los eventos
-- de fidelidad que la venta generó, agregando eventos inversos al ledger
-- (append-only) en vez de borrar.
-- ============================================================================

-- sale_create: idéntica firma; se agrega el llamado al engine.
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
  v_engine_events int    := 0;
  v_engine_result jsonb;
  v_card_org      uuid;
  v_customer_org  uuid;
begin
  if not public.has_permission(p_organization_id, 'sale.create') then
    raise exception 'not_authorized' using errcode = '42501';
  end if;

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

  for v_item in select * from jsonb_array_elements(p_items) loop
    v_computed_sub := v_computed_sub +
      ((v_item->>'quantity')::numeric * (v_item->>'unit_price_cents')::bigint)::bigint;
  end loop;
  if (v_computed_sub + coalesce(p_tax_cents, 0) - coalesce(p_discount_cents, 0)) <> p_total_cents then
    raise exception 'total_mismatch' using errcode = 'P0001';
  end if;
  for v_payment in select * from jsonb_array_elements(p_payments) loop
    v_computed_pay := v_computed_pay + (v_payment->>'amount_cents')::bigint;
  end loop;
  if v_computed_pay <> p_total_cents then
    raise exception 'payments_total_mismatch' using errcode = 'P0001';
  end if;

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

  for v_payment in select * from jsonb_array_elements(p_payments) loop
    insert into public.payments (sale_id, organization_id, method, amount_cents, reference)
    values (
      v_sale_id, p_organization_id,
      (v_payment->>'method')::public.payment_method,
      (v_payment->>'amount_cents')::bigint,
      v_payment->>'reference'
    );
  end loop;

  if p_card_id is not null then
    update public.cards
      set purchases_count = purchases_count + 1,
          lifetime_spent_cents = lifetime_spent_cents + p_total_cents,
          last_used_at = now()
      where id = p_card_id;
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, sale_id, after_data)
  values
    (p_organization_id, auth.uid(), 'sale.create', 'sale', v_sale_id,
     p_card_id, v_sale_id,
     jsonb_build_object('total_cents', p_total_cents, 'items', jsonb_array_length(p_items)));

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

  -- === Motor de beneficios (Fase 4) =========================================
  begin
    v_engine_result := public.benefit_engine_run(v_sale_id);
    v_engine_events := coalesce((v_engine_result->>'events')::int, 0);
  exception when others then
    -- El motor no debe abortar la venta si una regla mal configurada falla.
    -- Se registra en auditoría con el error para revisión.
    insert into public.audit_logs
      (organization_id, actor_user_id, action, entity_type, entity_id, sale_id, reason, after_data)
    values
      (p_organization_id, auth.uid(), 'benefit_engine.error', 'sale', v_sale_id, v_sale_id,
       sqlerrm, jsonb_build_object('sqlstate', sqlstate));
  end;

  return jsonb_build_object(
    'ok', true,
    'sale_id', v_sale_id,
    'invoice_id', v_invoice_id,
    'folio', v_folio,
    'benefit_events', v_engine_events
  );
end;
$$;

-- sale_void: revertir eventos generados por esta venta (ledger append-only).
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
  v_reversed   int := 0;
  v_event      public.loyalty_events%rowtype;
  v_reverse_type public.loyalty_event_type;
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

  update public.sales
    set status = 'voided',
        void_reason = p_reason,
        voided_at = now(),
        voided_by = auth.uid()
    where id = p_sale_id;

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

  -- Insertar eventos inversos por cada evento generado por esta venta.
  for v_event in
    select * from public.loyalty_events
      where source_sale_id = p_sale_id
        and event_type <> 'visit_reversed'
        and event_type <> 'reward_reversed'
  loop
    v_reverse_type := case v_event.event_type
      when 'visit_earned'  then 'visit_reversed'::public.loyalty_event_type
      when 'reward_earned' then 'reward_reversed'::public.loyalty_event_type
      else 'manual_adjustment'::public.loyalty_event_type
    end;
    insert into public.loyalty_events
      (organization_id, membership_id, branch_id, event_type,
       points_delta, reward_delta, source_event_id, source_sale_id,
       performed_by, notes, metadata)
    values
      (v_event.organization_id, v_event.membership_id, v_event.branch_id, v_reverse_type,
       -v_event.points_delta, -v_event.reward_delta, v_event.id, p_sale_id,
       auth.uid(), format('Reversión por anulación de venta: %s', p_reason),
       jsonb_build_object('reverses', v_event.id, 'reason', p_reason));
    v_reversed := v_reversed + 1;
  end loop;

  if v_sale.card_id is not null then
    update public.cards
      set purchases_count = greatest(purchases_count - 1, 0),
          lifetime_spent_cents = greatest(lifetime_spent_cents - v_sale.total_cents, 0)
      where id = v_sale.card_id;
  end if;

  insert into public.audit_logs
    (organization_id, actor_user_id, action, entity_type, entity_id, card_id, sale_id, reason, before_data, after_data)
  values
    (v_sale.organization_id, auth.uid(), 'sale.void', 'sale', p_sale_id,
     v_sale.card_id, p_sale_id, p_reason,
     jsonb_build_object('status', v_sale.status, 'total_cents', v_sale.total_cents),
     jsonb_build_object('status', 'voided', 'reversed_loyalty', v_reversed));

  return jsonb_build_object(
    'ok', true,
    'invoice_id', v_invoice_id,
    'reversed_loyalty', v_reversed
  );
end;
$$;

-- ============================================================================
-- down: reinstalar las versiones anteriores desde 20260819130100_cf2_sales_rpcs.
-- ============================================================================
