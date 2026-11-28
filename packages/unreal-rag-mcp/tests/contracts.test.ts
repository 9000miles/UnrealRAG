import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { ERROR_DEFINITIONS } from "../src/errors/generated.js";

function canonicalJson(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new TypeError("non-finite JSON number");
    if (Object.is(value, -0)) return "0";
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .sort(([left], [right]) => Buffer.from(left).compare(Buffer.from(right)));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonicalJson(item)}`).join(",")}}`;
  }
  throw new TypeError("unsupported JSON value");
}

const here = fileURLToPath(new URL(".", import.meta.url));
const root = join(here, "..", "..", "..", "..");
const authority = JSON.parse(readFileSync(join(root, "tests", "fixtures", "contracts", "error-registry.json"), "utf8")) as Record<string, [number, boolean, string[]]>;
assert.deepEqual(Object.keys(ERROR_DEFINITIONS).sort(), Object.keys(authority).sort());
for (const [code, [httpStatus, retryable, detailFields]] of Object.entries(authority)) {
  const actual = ERROR_DEFINITIONS[code as keyof typeof ERROR_DEFINITIONS];
  assert.equal(actual.httpStatus, httpStatus, code);
  assert.equal(actual.retryable, retryable, code);
  assert.deepEqual([...actual.detailFields].sort(), [...detailFields].sort(), code);
}

const roundtrip = JSON.parse(readFileSync(join(root, "tests", "fixtures", "contracts", "python-ts-roundtrip.json"), "utf8")) as { value: unknown; canonical_sha256: string };
const digest = createHash("sha256").update(canonicalJson(roundtrip.value), "utf8").digest("hex");
assert.equal(digest, roundtrip.canonical_sha256);
console.log(`contracts: ${Object.keys(authority).length} error mappings + shared RFC8785 fixture passed`);
