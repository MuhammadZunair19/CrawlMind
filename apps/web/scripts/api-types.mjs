import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import openapiTS, { astToString } from "openapi-typescript";

const source = "from crawlmind.main import app; import json; print(json.dumps(app.openapi(), sort_keys=True))";
const root = new URL("../../../", import.meta.url);
const python = process.env.CRAWLMIND_PYTHON || (process.platform === "win32" ? ".venv/Scripts/python.exe" : "python");
const schema = JSON.parse(execFileSync(python, ["-c", source], { cwd: root, encoding: "utf8", maxBuffer: 2 ** 22 }));
const generated = astToString(await openapiTS(schema, { alphabetize: true }));
const destination = new URL("../src/lib/api.generated.ts", import.meta.url);
if (process.argv.includes("--check")) {
  const existing = (await readFile(destination, "utf8")).replace(/\r\n/g, "\n");
  if (existing !== generated) {
    console.error("API types are stale. Run npm run api:generate.");
    process.exitCode = 1;
  }
} else {
  await writeFile(destination, generated);
}
