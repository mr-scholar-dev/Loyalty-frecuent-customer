/**
 * Role-based permissions (§6, Cliente Frecuente 2.0 §5).
 *
 * Frontend/business-logic policy source of truth. Authoritative enforcement
 * lives in PostgreSQL (RLS + SECURITY DEFINER RPCs) via `has_permission`.
 * Never trust this layer alone for security decisions (§ rule 9).
 *
 * The 24 slugs seeded in `supabase/migrations/20260819120000_cf2_core.sql`
 * (table `permissions`) are the authoritative catalog. The older enum values
 * kept below (RegisterVisit, ScanCard, ViewCustomerMinimal, ViewCustomerFull,
 * ReverseMovement, BlockMembership, ReissueCard, ConfigureOrganization,
 * ExportData, RedeemReward, ManageProgram, ManageBranches, InviteMembers,
 * ViewReports) are frontend-only aliases retained for the AI tool registry in
 * `lib/ai/tools.ts` and legacy tests — they do not exist in the DB and never
 * flow through `has_permission`.
 */

import { MemberRole } from "@/types/domain";

export const Permission = {
  // ---- Cliente Frecuente 2.0 (24 slugs — seed en la migración) ----------
  CustomerCreate: "customer.create",
  CustomerRead: "customer.read",
  CustomerUpdate: "customer.update",
  CustomerArchive: "customer.archive",
  CardCreate: "card.create",
  CardActivate: "card.activate",
  CardDisable: "card.disable",
  CardRead: "card.read",
  CardReissue: "card.reissue",
  SaleCreate: "sale.create",
  SaleRead: "sale.read",
  SaleVoid: "sale.void",
  InvoiceRead: "invoice.read",
  InvoiceEmit: "invoice.emit",
  InvoiceVoid: "invoice.void",
  BenefitAdjust: "benefit.adjust",
  BenefitRedeem: "benefit.redeem",
  ProgramManage: "program.manage",
  ReportsView: "reports.view",
  RolesManage: "roles.manage",
  AuditView: "audit.view",
  BranchesManage: "branches.manage",
  TeamInvite: "team.invite",
  SettingsManage: "settings.manage",

  // ---- Legacy aliases (solo frontend / AI tools) -------------------------
  ScanCard: "scan_card",
  ViewCustomerMinimal: "view_customer_minimal",
  ViewCustomerFull: "view_customer_full",
  RegisterVisit: "register_visit",
  RedeemReward: "redeem_reward",
  ReverseMovement: "reverse_movement",
  ViewReports: "view_reports",
  ExportData: "export_data",
  ManageProgram: "manage_program",
  ManageBranches: "manage_branches",
  InviteMembers: "invite_members",
  BlockMembership: "block_membership",
  ReissueCard: "reissue_card",
  ConfigureOrganization: "configure_organization",
} as const;
export type Permission = (typeof Permission)[keyof typeof Permission];

const NEW_PERMS: readonly Permission[] = [
  Permission.CustomerCreate,
  Permission.CustomerRead,
  Permission.CustomerUpdate,
  Permission.CustomerArchive,
  Permission.CardCreate,
  Permission.CardActivate,
  Permission.CardDisable,
  Permission.CardRead,
  Permission.CardReissue,
  Permission.SaleCreate,
  Permission.SaleRead,
  Permission.SaleVoid,
  Permission.InvoiceRead,
  Permission.InvoiceEmit,
  Permission.InvoiceVoid,
  Permission.BenefitAdjust,
  Permission.BenefitRedeem,
  Permission.ProgramManage,
  Permission.ReportsView,
  Permission.RolesManage,
  Permission.AuditView,
  Permission.BranchesManage,
  Permission.TeamInvite,
  Permission.SettingsManage,
];

const LEGACY_PERMS: readonly Permission[] = [
  Permission.ScanCard,
  Permission.ViewCustomerMinimal,
  Permission.ViewCustomerFull,
  Permission.RegisterVisit,
  Permission.RedeemReward,
  Permission.ReverseMovement,
  Permission.ViewReports,
  Permission.ExportData,
  Permission.ManageProgram,
  Permission.ManageBranches,
  Permission.InviteMembers,
  Permission.BlockMembership,
  Permission.ReissueCard,
  Permission.ConfigureOrganization,
];

const ALL_PERMISSIONS: readonly Permission[] = [...NEW_PERMS, ...LEGACY_PERMS];

/**
 * Permission matrix per role. Mirrors the seed of role_permissions in the DB
 * for the 24 new slugs, and preserves the legacy matrix for the aliased ones.
 */
const ROLE_PERMISSIONS: Record<MemberRole, ReadonlySet<Permission>> = {
  [MemberRole.Owner]: new Set<Permission>(ALL_PERMISSIONS),
  [MemberRole.Admin]: new Set<Permission>(ALL_PERMISSIONS),
  [MemberRole.Manager]: new Set<Permission>([
    // Nuevos
    Permission.CustomerRead,
    Permission.CustomerUpdate,
    Permission.CardRead,
    Permission.CardActivate,
    Permission.CardDisable,
    Permission.SaleRead,
    Permission.SaleVoid,
    Permission.InvoiceRead,
    Permission.InvoiceVoid,
    Permission.BenefitAdjust,
    Permission.BenefitRedeem,
    Permission.ReportsView,
    Permission.AuditView,
    Permission.TeamInvite,
    // Legacy compat
    Permission.ScanCard,
    Permission.ViewCustomerMinimal,
    Permission.ViewCustomerFull,
    Permission.RegisterVisit,
    Permission.RedeemReward,
    Permission.ReverseMovement,
    Permission.ViewReports,
    Permission.BlockMembership,
    Permission.ReissueCard,
    Permission.InviteMembers,
  ]),
  [MemberRole.Cashier]: new Set<Permission>([
    Permission.CustomerCreate,
    Permission.CustomerRead,
    Permission.CustomerUpdate,
    Permission.CardCreate,
    Permission.CardRead,
    Permission.SaleCreate,
    Permission.SaleRead,
    Permission.InvoiceEmit,
    Permission.InvoiceRead,
    Permission.BenefitRedeem,
    Permission.ScanCard,
    Permission.RegisterVisit,
    Permission.RedeemReward,
    Permission.ViewCustomerMinimal,
  ]),
  [MemberRole.Sales]: new Set<Permission>([
    Permission.CustomerRead,
    Permission.CardRead,
    Permission.SaleCreate,
    Permission.SaleRead,
    Permission.InvoiceRead,
    Permission.ScanCard,
    Permission.ViewCustomerMinimal,
  ]),
  [MemberRole.Auditor]: new Set<Permission>([
    Permission.CustomerRead,
    Permission.CardRead,
    Permission.SaleRead,
    Permission.InvoiceRead,
    Permission.ReportsView,
    Permission.AuditView,
    Permission.ViewReports,
  ]),
  [MemberRole.Support]: new Set<Permission>([
    Permission.CustomerRead,
    Permission.CustomerUpdate,
    Permission.CardRead,
    Permission.SaleRead,
    Permission.InvoiceRead,
    Permission.ViewCustomerMinimal,
  ]),
  [MemberRole.Employee]: new Set<Permission>([
    // Legacy (Fase 3 original)
    Permission.ScanCard,
    Permission.ViewCustomerMinimal,
    Permission.RegisterVisit,
    Permission.RedeemReward,
    // Equivalentes nuevos, para que la UI Fase 1+ funcione
    Permission.CustomerRead,
    Permission.CardRead,
    Permission.BenefitRedeem,
    Permission.SaleCreate,
  ]),
};

const VALID_ROLES: ReadonlySet<string> = new Set(Object.values(MemberRole));

/**
 * Narrow a role coming from the database (text) to MemberRole. Anything
 * unrecognised falls back to Employee — the least-privileged role — so a bad
 * or future value can never widen access.
 */
export function toMemberRole(value: string | null | undefined): MemberRole {
  return value && VALID_ROLES.has(value)
    ? (value as MemberRole)
    : MemberRole.Employee;
}

/** Whether a role's template grants a permission. UI hint only. */
export function can(role: MemberRole, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role]?.has(permission) ?? false;
}

/** All permissions granted by a role template (as array, for UI listing). */
export function permissionsFor(role: MemberRole): Permission[] {
  return Array.from(ROLE_PERMISSIONS[role] ?? []);
}

/** All known permissions (useful for admin UIs / test matrices). */
export function allPermissions(): readonly Permission[] {
  return ALL_PERMISSIONS;
}
