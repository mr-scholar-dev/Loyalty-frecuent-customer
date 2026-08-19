-- ============================================================================
-- pgTAP · Cliente Frecuente 2.0 · has_permission + card RPCs + customer_upsert
-- Ejecutar con: supabase test db
-- ============================================================================
begin;
select plan(9);

-- --- Datos base (superusuario) ----------------------------------------------
insert into auth.users (id, aud, role, email) values
  ('11110000-0000-4000-8000-000000000001', 'authenticated', 'authenticated', 'owner-cf2@example.com'),
  ('11110000-0000-4000-8000-000000000002', 'authenticated', 'authenticated', 'auditor-cf2@example.com');
insert into public.profiles (id, full_name) values
  ('11110000-0000-4000-8000-000000000001', 'Owner CF2'),
  ('11110000-0000-4000-8000-000000000002', 'Auditor CF2');
insert into public.organizations (id, name, slug, status) values
  ('22220000-0000-4000-8000-000000000000', 'Org CF2', 'org-cf2', 'active');
insert into public.organization_members (organization_id, user_id, role, status) values
  ('22220000-0000-4000-8000-000000000000', '11110000-0000-4000-8000-000000000001', 'owner', 'active'),
  ('22220000-0000-4000-8000-000000000000', '11110000-0000-4000-8000-000000000002', 'auditor', 'active');

-- --- Comportamiento de has_permission --------------------------------------
-- Owner
select set_config('request.jwt.claims',
  '{"sub":"11110000-0000-4000-8000-000000000001","role":"authenticated"}', true);
set local role authenticated;

select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'card.create'),
  true, 'owner tiene card.create');
select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'roles.manage'),
  true, 'owner tiene roles.manage');

-- Auditor: solo lectura
select set_config('request.jwt.claims',
  '{"sub":"11110000-0000-4000-8000-000000000002","role":"authenticated"}', true);
set local role authenticated;

select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'card.read'),
  true, 'auditor puede leer tarjetas');
select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'card.create'),
  false, 'auditor NO puede crear tarjetas');
select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'sale.void'),
  false, 'auditor NO puede anular ventas');

-- --- Override de miembro concede un permiso -----------------------------
reset role;
insert into public.member_permissions (organization_member_id, permission, granted)
select id, 'card.create', true
  from public.organization_members
  where user_id = '11110000-0000-4000-8000-000000000002';

select set_config('request.jwt.claims',
  '{"sub":"11110000-0000-4000-8000-000000000002","role":"authenticated"}', true);
set local role authenticated;
select is(
  public.has_permission('22220000-0000-4000-8000-000000000000', 'card.create'),
  true, 'override granted concede card.create al auditor');

-- --- customer_upsert dedupe y creación ---------------------------------
-- El auditor no tiene customer.create; owner sí.
select set_config('request.jwt.claims',
  '{"sub":"11110000-0000-4000-8000-000000000001","role":"authenticated"}', true);
set local role authenticated;

-- Primera creación
select is(
  (public.customer_upsert(
    '22220000-0000-4000-8000-000000000000',
    'Juan Pérez',
    '8888-1111',
    '+50688881111',
    '1-1234-5678',
    'juan@example.com',
    null, null, false, true, false
  )->>'ok')::boolean,
  true, 'primer customer_upsert crea el cliente');

-- Segunda con misma cédula → devuelve posibles duplicados
select is(
  (public.customer_upsert(
    '22220000-0000-4000-8000-000000000000',
    'Juan Otro',
    '8888-2222',
    '+50688882222',
    '1-1234-5678',
    null, null, null, false, true, false
  )->>'reason'),
  'possible_duplicates', 'segunda con misma cédula devuelve possible_duplicates');

-- Con p_force = true, crea igual
select is(
  (public.customer_upsert(
    '22220000-0000-4000-8000-000000000000',
    'Juan Otro',
    '8888-3333',
    '+50688883333',
    '1-1234-5678',
    null, null, null, false, true, true
  )->>'created')::boolean,
  true, 'p_force=true crea aun con posibles duplicados');

select * from finish();
rollback;
