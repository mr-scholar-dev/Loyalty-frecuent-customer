import { describe, expect, it } from "vitest";
import { can, Permission, toMemberRole } from "@/lib/permissions/roles";
import { MemberRole } from "@/types/domain";

/**
 * `toMemberRole` narrows the role column (plain text in the database) before
 * it gates anything — including which tools the AI agent is even shown. An
 * unrecognised value must fall to the least privilege, never the most.
 */
describe("toMemberRole", () => {
  it("passes through the known roles", () => {
    expect(toMemberRole("owner")).toBe(MemberRole.Owner);
    expect(toMemberRole("admin")).toBe(MemberRole.Admin);
    expect(toMemberRole("manager")).toBe(MemberRole.Manager);
    expect(toMemberRole("cashier")).toBe(MemberRole.Cashier);
    expect(toMemberRole("sales")).toBe(MemberRole.Sales);
    expect(toMemberRole("auditor")).toBe(MemberRole.Auditor);
    expect(toMemberRole("support")).toBe(MemberRole.Support);
    expect(toMemberRole("employee")).toBe(MemberRole.Employee);
  });

  it("falls back to the least-privileged role for unknown input", () => {
    for (const value of ["superuser", "root", "", null, undefined]) {
      expect(toMemberRole(value)).toBe(MemberRole.Employee);
    }
  });

  it("grants no elevated permission to the fallback role", () => {
    const role = toMemberRole("root");
    expect(can(role, Permission.ProgramManage)).toBe(false);
    expect(can(role, Permission.RolesManage)).toBe(false);
    expect(can(role, Permission.CardDisable)).toBe(false);
    expect(can(role, Permission.SettingsManage)).toBe(false);
    // Still able to do its own job.
    expect(can(role, Permission.SaleCreate)).toBe(true);
    expect(can(role, Permission.CardRead)).toBe(true);
  });
});
