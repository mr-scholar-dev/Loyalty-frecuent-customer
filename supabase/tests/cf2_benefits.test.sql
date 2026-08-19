-- ============================================================================
-- pgTAP · Cliente Frecuente 2.0 · Fase 4 · Motor de beneficios
-- Ejecutar con: supabase test db
-- ============================================================================
begin;
select plan(6);

insert into auth.users (id, aud, role, email) values
  ('77770000-0000-4000-8000-000000000001', 'authenticated', 'authenticated', 'owner-benefits@example.com');
insert into public.profiles (id, full_name) values
  ('77770000-0000-4000-8000-000000000001', 'Owner Benefits');
insert into public.organizations (id, name, slug, status) values
  ('88880000-0000-4000-8000-000000000000', 'Org Benefits', 'org-benefits', 'active');
insert into public.organization_members (organization_id, user_id, role, status) values
  ('88880000-0000-4000-8000-000000000000', '77770000-0000-4000-8000-000000000001', 'owner', 'active');
insert into public.customers (id, organization_id, full_name, phone_raw, phone_normalized) values
  ('99990000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000', 'Cliente B', '8', '+50699990000');
insert into public.vehicles
  (id, organization_id, customer_id, license_plate_raw, license_plate_normalized)
values
  ('aaaa0000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000',
   '99990000-0000-4000-8000-000000000000', 'BEN-1', 'BEN1');
insert into public.loyalty_programs
  (id, organization_id, name, paid_visits_required, reward_quantity, status)
values
  ('bbbb0000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000',
   'Prog Ben', 9, 1, 'active');
insert into public.memberships
  (id, organization_id, customer_id, vehicle_id, loyalty_program_id,
   public_token_hash, public_token_prefix, status)
values
  ('cccc0000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000',
   '99990000-0000-4000-8000-000000000000', 'aaaa0000-0000-4000-8000-000000000000',
   'bbbb0000-0000-4000-8000-000000000000', 'ben-hash', 'ben', 'active');
insert into public.membership_balances (membership_id, organization_id) values
  ('cccc0000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000');
insert into public.cards
  (id, organization_id, customer_id, membership_id, card_number,
   public_token_hash, public_token_prefix, status)
values
  ('dddd0000-0000-4000-8000-000000000000', '88880000-0000-4000-8000-000000000000',
   '99990000-0000-4000-8000-000000000000', 'cccc0000-0000-4000-8000-000000000000',
   'CF-000001', 'ben-card-hash', 'benc', 'active');

-- --- Impersonar owner y crear regla points_per_amount ----------------------
select set_config('request.jwt.claims',
  '{"sub":"77770000-0000-4000-8000-000000000001","role":"authenticated"}', true);
set local role authenticated;

select is(
  (public.benefit_rule_upsert(
    '88880000-0000-4000-8000-000000000000'::uuid,
    null,
    '1 punto por cada ₡1000',
    null,
    'points_per_amount'::public.benefit_rule_type,
    '{"amount_cents_per_point": 100000}'::jsonb,
    50,
    'active'::public.benefit_rule_status,
    null, null
  )->>'ok')::boolean,
  true, 'benefit_rule_upsert crea regla activa');

-- --- Venta con tarjeta → engine debe generar puntos ------------------------
select is(
  (public.sale_create(
    '88880000-0000-4000-8000-000000000000'::uuid,
    '[{"name":"Lavado","quantity":1,"unit_price_cents":500000}]'::jsonb,
    '[{"method":"cash","amount_cents":500000}]'::jsonb,
    500000, 0, 0,
    '99990000-0000-4000-8000-000000000000'::uuid,
    'dddd0000-0000-4000-8000-000000000000'::uuid,
    null, 'CRC', null, null, 'idem-ben-1', true
  )->>'benefit_events')::int,
  1, 'sale_create dispara 1 evento del engine');

-- El evento debe tener source_sale_id y points_delta = 5000/1000 = 5.
select is(
  (select points_delta from public.loyalty_events
     where organization_id = '88880000-0000-4000-8000-000000000000'
       and source_sale_id is not null),
  5, 'points_delta = 5 (₡5000 / 1000)');

select is(
  (select count(*)::int from public.loyalty_events
     where source_sale_id is not null),
  1, '1 evento con source_sale_id');

-- --- sale_void debe insertar evento inverso --------------------------------
select is(
  (public.sale_void(
    (select id from public.sales
       where organization_id = '88880000-0000-4000-8000-000000000000' limit 1),
    'Prueba de reversión'
  )->>'reversed_loyalty')::int,
  1, 'sale_void reversa 1 evento');

select is(
  (select sum(points_delta)::int from public.loyalty_events
     where organization_id = '88880000-0000-4000-8000-000000000000'),
  0, 'suma neta de puntos = 0 tras reversión');

select * from finish();
rollback;
