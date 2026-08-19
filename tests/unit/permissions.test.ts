import { describe, expect, it } from "vitest";
import {
  can,
  permissionsFor,
  allPermissions,
  Permission,
} from "@/lib/permissions/roles";
import { MemberRole } from "@/types/domain";

describe("role permissions (Cliente Frecuente 2.0 §5)", () => {
  it("owner and admin have every permission", () => {
    for (const perm of allPermissions()) {
      expect(can(MemberRole.Owner, perm)).toBe(true);
      expect(can(MemberRole.Admin, perm)).toBe(true);
    }
  });

  it("cashier can register sales but cannot manage the program or roles", () => {
    expect(can(MemberRole.Cashier, Permission.SaleCreate)).toBe(true);
    expect(can(MemberRole.Cashier, Permission.CardCreate)).toBe(true);
    expect(can(MemberRole.Cashier, Permission.InvoiceEmit)).toBe(true);
    expect(can(MemberRole.Cashier, Permission.BenefitRedeem)).toBe(true);
    expect(can(MemberRole.Cashier, Permission.ProgramManage)).toBe(false);
    expect(can(MemberRole.Cashier, Permission.RolesManage)).toBe(false);
    expect(can(MemberRole.Cashier, Permission.CardDisable)).toBe(false);
    expect(can(MemberRole.Cashier, Permission.SettingsManage)).toBe(false);
  });

  it("sales can create sales but cannot emit or void invoices", () => {
    expect(can(MemberRole.Sales, Permission.SaleCreate)).toBe(true);
    expect(can(MemberRole.Sales, Permission.SaleRead)).toBe(true);
    expect(can(MemberRole.Sales, Permission.InvoiceRead)).toBe(true);
    expect(can(MemberRole.Sales, Permission.InvoiceEmit)).toBe(false);
    expect(can(MemberRole.Sales, Permission.InvoiceVoid)).toBe(false);
    expect(can(MemberRole.Sales, Permission.CustomerCreate)).toBe(false);
  });

  it("auditor is read-only", () => {
    expect(can(MemberRole.Auditor, Permission.CustomerRead)).toBe(true);
    expect(can(MemberRole.Auditor, Permission.SaleRead)).toBe(true);
    expect(can(MemberRole.Auditor, Permission.AuditView)).toBe(true);
    expect(can(MemberRole.Auditor, Permission.ReportsView)).toBe(true);
    expect(can(MemberRole.Auditor, Permission.CustomerCreate)).toBe(false);
    expect(can(MemberRole.Auditor, Permission.SaleCreate)).toBe(false);
    expect(can(MemberRole.Auditor, Permission.CardCreate)).toBe(false);
  });

  it("manager can reverse and view reports but cannot manage program or roles", () => {
    expect(can(MemberRole.Manager, Permission.SaleVoid)).toBe(true);
    expect(can(MemberRole.Manager, Permission.ReportsView)).toBe(true);
    expect(can(MemberRole.Manager, Permission.BenefitAdjust)).toBe(true);
    expect(can(MemberRole.Manager, Permission.ProgramManage)).toBe(false);
    expect(can(MemberRole.Manager, Permission.RolesManage)).toBe(false);
    expect(can(MemberRole.Manager, Permission.SettingsManage)).toBe(false);
  });

  it("owner has strictly more permissions than employee", () => {
    expect(permissionsFor(MemberRole.Owner).length).toBeGreaterThan(
      permissionsFor(MemberRole.Employee).length,
    );
  });

  it("legacy permission slugs still gate the AI tool registry", () => {
    // Kept as frontend-only aliases for lib/ai/tools.ts.
    expect(can(MemberRole.Owner, Permission.ManageProgram)).toBe(true);
    expect(can(MemberRole.Manager, Permission.ReverseMovement)).toBe(true);
    expect(can(MemberRole.Employee, Permission.RegisterVisit)).toBe(true);
    expect(can(MemberRole.Employee, Permission.ManageProgram)).toBe(false);
  });
});
