import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { Ajv2020 } from "ajv/dist/2020.js";
import type { ErrorObject } from "ajv";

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

const mcpSchema = JSON.parse(readFileSync(join(root, "contracts", "mcp-tools.schema.json"), "utf8")) as {
  properties: { evidence_requirements: object };
};
const ajv = new Ajv2020({ allErrors: true, strict: true, allowUnionTypes: true });
const validateEvidenceRequirementsSchema = ajv.compile(mcpSchema.properties.evidence_requirements);
function validateEvidenceRequirements(value: unknown): void {
  if (!validateEvidenceRequirementsSchema(value)) {
    const details = (validateEvidenceRequirementsSchema.errors ?? []).map((error: ErrorObject) => `${error.instancePath} ${error.message}`).join("; ");
    throw new Error(details);
  }
}

const roundtrip = JSON.parse(readFileSync(join(root, "tests", "fixtures", "contracts", "python-ts-roundtrip.json"), "utf8")) as {
  value: unknown;
  canonical_sha256: string;
  invalid_values: Record<string, unknown>;
  expected_failure_set: string[];
};
const encoded = canonicalJson(roundtrip.value);
const decoded: unknown = JSON.parse(encoded);
validateEvidenceRequirements(decoded);
assert.equal(canonicalJson(decoded), encoded);
const digest = createHash("sha256").update(encoded, "utf8").digest("hex");
assert.equal(digest, roundtrip.canonical_sha256);
const failures: string[] = [];
for (const [name, value] of Object.entries(roundtrip.invalid_values)) {
  try {
    validateEvidenceRequirements(value);
  } catch {
    failures.push(name);
  }
}
assert.deepEqual(failures.sort(), [...roundtrip.expected_failure_set].sort());
console.log(`contracts: ${Object.keys(authority).length} error mappings + shared decode/validate/encode/RFC8785/failure-set passed`);
