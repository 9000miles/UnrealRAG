import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { Ajv2020 } from "ajv/dist/2020.js";
import type { ErrorObject } from "ajv";
import formatsModule from "ajv-formats";

import type { CrossLanguageFixture } from "../src/contracts/generated/cross-language-fixture.js";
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

const schema = JSON.parse(readFileSync(join(root, "tests", "fixtures", "contracts", "cross-language.schema.json"), "utf8"));
const ajv = new Ajv2020({ allErrors: true, strict: true, allowUnionTypes: true });
const addFormats = "default" in formatsModule ? formatsModule.default : formatsModule;
addFormats(ajv);
const validate = ajv.compile(schema);
function validateContract(value: unknown): asserts value is CrossLanguageFixture {
  if (!validate(value)) {
    const details = (validate.errors ?? []).map((error: ErrorObject) => `${error.instancePath} ${error.message}`).join("; ");
    throw new Error(details);
  }
}

const roundtrip = JSON.parse(readFileSync(join(root, "tests", "fixtures", "contracts", "cross-language-roundtrip.json"), "utf8")) as {
  value: unknown;
  canonical_sha256: string;
  invalid_values: Record<string, unknown>;
  expected_failure_set: string[];
};
validateContract(roundtrip.value);
const typed: CrossLanguageFixture = roundtrip.value;
const encoded = canonicalJson(typed);
const decoded: unknown = JSON.parse(encoded);
validateContract(decoded);
assert.equal(canonicalJson(decoded), encoded);
assert.equal(createHash("sha256").update(encoded, "utf8").digest("hex"), roundtrip.canonical_sha256);
const failures = Object.entries(roundtrip.invalid_values).flatMap(([name, value]) => {
  try { validateContract(value); return []; } catch { return [name]; }
});
assert.deepEqual(failures.sort(), [...roundtrip.expected_failure_set].sort());
console.log(`contracts: ${Object.keys(authority).length} error mappings + root/$ref/format/generated-type roundtrip passed`);
