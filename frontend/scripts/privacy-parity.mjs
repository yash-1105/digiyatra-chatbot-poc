// The browser and backend screeners must decide alike. Compiles screen.ts and runs it on the shared cases.
//   node scripts/privacy-parity.mjs [cases.json ...]   (default: backend/tests/data/privacy_cases.json)
// Prints one JSON object; exits 1 on a wrong decision or if the two rule files differ.
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const lib = join(root, "frontend/src/lib/privacy");
const rules = readFileSync(join(lib, "rules.json"), "utf8");
const dir = mkdtempSync(join(tmpdir(), "privacy-"));
try {
  const source = readFileSync(join(lib, "screen.ts"), "utf8").replace('import rules from "./rules.json";', `const rules = ${rules};`);
  const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } });
  writeFileSync(join(dir, "screen.mjs"), js.outputText);
  const { screenMessage, screenOutput } = await import(pathToFileURL(join(dir, "screen.mjs")).href);
  const files = process.argv.slice(2);
  const cases = (files.length ? files : [join(root, "backend/tests/data/privacy_cases.json")])
    .flatMap((f) => JSON.parse(readFileSync(f, "utf8")).cases);
  const started = performance.now();
  const decisions = cases.map((c) => screenMessage(c.text, c.turns ?? []).length > 0);
  const ms = (performance.now() - started) / cases.length;
  const wrong = cases.flatMap((c, i) => (decisions[i] === (c.block ?? !!c.category) ? [] : [i]));
  const sameRules = rules === readFileSync(join(root, "backend/app/security/privacy_rules.json"), "utf8");
  console.log(JSON.stringify({
    cases: cases.length, wrong, sameRules, msPerCase: Number(ms.toFixed(3)), decisions,
    output: cases.map((c) => screenOutput(c.text).length > 0),
  }));
  process.exitCode = files.length === 0 && (wrong.length > 0 || !sameRules) ? 1 : 0;
} finally {
  rmSync(dir, { recursive: true, force: true });
}
