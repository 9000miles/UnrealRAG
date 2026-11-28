// Generated-type fixture authority used by the cross-language contract test.
export interface CrossLanguagePayload {
  profile: "claim_support";
  claim_key: string;
  digest: string;
}

export interface CrossLanguageFixture {
  schema_version: 1;
  published_at: string;
  payload: CrossLanguagePayload;
}
