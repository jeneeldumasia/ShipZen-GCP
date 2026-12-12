import { test } from "node:test";
import assert from "node:assert/strict";

import { parseDotenv } from "./dotenv.ts";

test("a typical .env file", () => {
  const { vars, problems } = parseDotenv([
    "# database",
    "DB_URL=postgres://u:p@host:5432/db",
    "",
    "export API_KEY = abc123   # from the dashboard",
    "EMPTY=",
    "URL_WITH_HASH=https://x.example/#top",
  ].join("\n"));
  assert.deepEqual(vars, {
    DB_URL: "postgres://u:p@host:5432/db",
    API_KEY: "abc123",
    EMPTY: "",
    URL_WITH_HASH: "https://x.example/#top",
  });
  assert.deepEqual(problems, []);
});

test("quoted values", () => {
  const { vars } = parseDotenv([
    `GREETING="Hello \\"world\\"\\nbye"`,
    `RAW='keep \\n # as is'`,
    `SPACES="  padded  " # comment`,
  ].join("\r\n"));
  assert.equal(vars.GREETING, 'Hello "world"\nbye');
  assert.equal(vars.RAW, "keep \\n # as is");
  assert.equal(vars.SPACES, "  padded  ");
});

test("a double-quoted value can span lines", () => {
  const { vars, problems } = parseDotenv('KEY="-----BEGIN KEY-----\nabc\n-----END KEY-----"\nNEXT=1');
  assert.equal(vars.KEY, "-----BEGIN KEY-----\nabc\n-----END KEY-----");
  assert.equal(vars.NEXT, "1");
  assert.deepEqual(problems, []);
});

test("bad lines are reported with their line numbers, the rest still read", () => {
  const { vars, problems } = parseDotenv("lower=1\nJUST_A_WORD\nOK=2\n1ST=3\nOPEN='x");
  assert.deepEqual(vars, { OK: "2" });
  assert.deepEqual(problems.map((p) => p.line), [1, 2, 4, 5]);
  assert.match(problems[0].reason, /lower isn't a valid name/);
});

test("a later line for the same key wins", () => {
  assert.deepEqual(parseDotenv("A=1\nA=2").vars, { A: "2" });
});
