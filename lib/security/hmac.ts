import "server-only";
import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

/**
 * HMAC-SHA256 utilities for the POS ingest endpoint (§Fase 3).
 *
 * Flow:
 *  1. The owner generates a POS secret from the dashboard: `issuePosSecret()`
 *     returns { secret, hash, prefix }. Only the hash+prefix are persisted
 *     (invoicing_settings.pos_secret_hash / pos_secret_prefix). The plaintext
 *     is shown to the user once.
 *  2. The POS signs each request as: `sha256(secret + "." + rawBody)` sent in
 *     the `x-cf-signature` header, along with `x-cf-org` = organization id.
 *  3. The endpoint recomputes the signature and compares in constant time.
 *
 * The secret itself is never stored in the database in plain text.
 */

const SECRET_BYTES = 32; // 256 bits
export const POS_SECRET_PREFIX_LENGTH = 8;

export interface IssuedPosSecret {
  /** Plaintext secret — return to the user once, do not persist. */
  secret: string;
  /** SHA-256 hash of the secret (stored). */
  hash: string;
  /** Non-secret prefix stored for support/diagnostics. */
  prefix: string;
}

/** Generate a fresh POS secret bundle. */
export function issuePosSecret(): IssuedPosSecret {
  const secret = randomBytes(SECRET_BYTES).toString("base64url");
  return {
    secret,
    hash: hashPosSecret(secret),
    prefix: secret.slice(0, POS_SECRET_PREFIX_LENGTH),
  };
}

/** SHA-256 hex hash of a POS secret (for equality lookup). */
export function hashPosSecret(secret: string): string {
  return createHash("sha256").update(secret).digest("hex");
}

/** Compute the request signature: hex(HMAC-SHA256(secret, rawBody)). */
export function signPosPayload(secret: string, rawBody: string): string {
  return createHmac("sha256", secret).update(rawBody).digest("hex");
}

/**
 * Constant-time comparison of two hex signatures. Returns false on any
 * length/format mismatch rather than throwing.
 */
export function verifySignature(expected: string, presented: string): boolean {
  if (!expected || !presented) return false;
  let a: Buffer;
  let b: Buffer;
  try {
    a = Buffer.from(expected, "hex");
    b = Buffer.from(presented, "hex");
  } catch {
    return false;
  }
  if (a.length !== b.length || a.length === 0) return false;
  return timingSafeEqual(a, b);
}
