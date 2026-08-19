-- ============================================================================
-- pgTAP · Cliente Frecuente 2.0 · Fase 2 · sales & invoices
-- Ejecutar con: supabase test db
-- ============================================================================
begin;
select plan(10);

-- --- Datos base -------------------------------------------------------------
insert into auth.users (id, aud, role, email) values
  ('33330000-0000-4000-8000-000000000001', 'authenticated', 'authenticated', 'owner-sales@example.com'),
  ('33330000-0000-4000-8000-000000000002', 'authenticated', 'authenticated', 'auditor-sales@example.com');
insert into public.profiles (id, full_name) values
  ('33330000-0000-4000-8000-000000000001', 'Owner Sales'),
  ('33330000-0000-4000-8000-000000000002', 'Auditor Sales');
insert into public.organizations (id, name, slug, status) values
  ('44440000-0000-4000-8000-000000000000', 'Org Sales', 'org-sales', 'active');
insert into public.organization_members (organization_id, user_id, role, status) values
  ('44440000-0000-4000-8000-000000000000', '33330000-0000-4000-8000-000000000001', 'owner', 'active'),
  ('44440000-0000-4000-8000-000000000000', '33330000-0000-4000-8000-000000000002', 'auditor', 'active');
insert into public.customers (id, organization_id, full_name, phone_raw, phone_normalized) values
  ('55550000-0000-4000-8000-000000000000', '44440000-0000-4000-8000-000000000000', 'Cliente S', '8', '+50655555555');
insert into public.cards
  (id, organization_id, customer_id, card_number, public_token_hash, public_token_prefix, status)
values
  ('66660000-0000-4000-8000-000000000000', '44440000-0000-4000-8000-000000000000',
   '55550000-0000-4000-8000-000000000000',
   'CF-000001', 'sales-hash', 'sales', 'active');

-- --- Impersonar owner -------------------------------------------------------
select set_config('request.jwt.claims',
  '{"sub":"33330000-0000-4000-8000-000000000001","role":"authenticated"}', true);
set local role authenticated;

-- --- sale_create feliz ------------------------------------------------------
select is(
  (public.sale_create(
    '44440000-0000-4000-8000-000000000000'::uuid,
    '[{"name":"Lavado premium","quantity":1,"unit_price_cents":800000}]'::jsonb,
    '[{"method":"cash","amount_cents":800000}]'::jsonb,
    800000,
    0, 0,
    '55550000-0000-4000-8000-000000000000'::uuid,
    '66660000-0000-4000-8000-000000000000'::uuid,
    null, 'CRC', null, null, 'idem-1', true
  )->>'ok')::boolean,
  true, 'sale_create con item feliz devuelve ok');

select is(
  (select count(*)::int from public.sales
    where organization_id = '44440000-0000-4000-8000-000000000000'),
  1, 'hay 1 venta');

select is(
  (select count(*)::int from public.invoices
    where organization_id = '44440000-0000-4000-8000-000000000000'),
  1, 'se emitió 1 factura interna');

select is(
  (select purchases_count from public.cards
    where id = '66660000-0000-4000-8000-000000000000'),
  1, 'card.purchases_count = 1');
select is(
  (select lifetime_spent_cents from public.cards
    where id = '66660000-0000-4000-8000-000000000000'),
  800000::bigint, 'card.lifetime_spent_cents = 800000');

-- --- Idempotencia -----------------------------------------------------------
select is(
  (public.sale_create(
    '44440000-0000-4000-8000-000000000000'::uuid,
    '[{"name":"Lavado premium","quantity":1,"unit_price_cents":800000}]'::jsonb,
    '[{"method":"cash","amount_cents":800000}]'::jsonb,
    800000,
    0, 0,
    '55550000-0000-4000-8000-000000000000'::uuid,
    '66660000-0000-4000-8000-000000000000'::uuid,
    null, 'CRC', null, null, 'idem-1', true
  )->>'idempotent')::boolean,
  true, 'segunda llamada con misma idempotency_key es idempotente');

select is(
  (select count(*)::int from public.sales
    where organization_id = '44440000-0000-4000-8000-000000000000'),
  1, 'sigue habiendo solo 1 venta después de la 2da llamada');

-- --- total_mismatch ---------------------------------------------------------
select throws_ok($$
  select public.sale_create(
    '44440000-0000-4000-8000-000000000000'::uuid,
    '[{"name":"Lavado","quantity":1,"unit_price_cents":500000}]'::jsonb,
    '[{"method":"cash","amount_cents":500000}]'::jsonb,
    999999,
    0, 0,
    null, null, null, 'CRC', null, null, 'idem-mismatch', true
  )
$$, 'P0001', 'total_mismatch',
   'sale_create rechaza total incorrecto');

-- --- sale_void revierte proyecciones ---------------------------------------
select is(
  (public.sale_void(
    (select id from public.sales
       where organization_id = '44440000-0000-4000-8000-000000000000'
       limit 1),
    'Motivo de anulación'
  )->>'ok')::boolean,
  true, 'sale_void anula OK con motivo');

select is(
  (select purchases_count from public.cards
    where id = '66660000-0000-4000-8000-000000000000'),
  0, 'card.purchases_count vuelve a 0 tras anular');

select * from finish();
rollback;
