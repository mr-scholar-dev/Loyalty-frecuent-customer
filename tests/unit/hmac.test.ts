import { describe, expect, it } from "vitest";
import {
  issuePosSecret,
  hashPosSecret,
  signPosPayload,
  verifySignature,
} from "@/lib/security/hmac";

describe("POS HMAC helpers", () => {
  it("issuePosSecret returns matching secret/hash/prefix", () => {
    const bundle = issuePosSecret();
    expect(bundle.secret.length).toBeGreaterThan(20);
    expect(bundle.hash).toHaveLength(64);
    expect(bundle.prefix).toBe(bundle.secret.slice(0, 8));
    expect(hashPosSecret(bundle.secret)).toBe(bundle.hash);
  });

  it("issuePosSecret is unpredictable across calls", () => {
    const a = issuePosSecret();
    const b = issuePosSecret();
    expect(a.secret).not.toBe(b.secret);
    expect(a.hash).not.toBe(b.hash);
  });

  it("signPosPayload is deterministic and verifies against the same secret", () => {
    const secret = "super-secret";
    const body = '{"total":1000}';
    const sig = signPosPayload(secret, body);
    expect(sig).toHaveLength(64);
    expect(signPosPayload(secret, body)).toBe(sig);
    expect(verifySignature(sig, sig)).toBe(true);
  });

  it("signature changes when the body changes", () => {
    const secret = "abc";
    const a = signPosPayload(secret, "{\"x\":1}");
    const b = signPosPayload(secret, "{\"x\":2}");
    expect(a).not.toBe(b);
  });

  it("verifySignature rejects malformed input", () => {
    expect(verifySignature("", "")).toBe(false);
    expect(verifySignature("nothex", "nothex")).toBe(false);
    expect(verifySignature("ab", "abcd")).toBe(false);
  });
});
