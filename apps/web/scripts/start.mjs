import { cp } from "node:fs/promises";
import { parseArgs } from "node:util";

const { values } = parseArgs({ options: { port: { type: "string", default: "3000" } } });
if (!/^\d{1,5}$/.test(values.port) || Number(values.port) < 1 || Number(values.port) > 65535) {
  throw new Error("Choose a valid local web port");
}
const standalone = new URL("../.next/standalone/", import.meta.url);
await cp(new URL("../.next/static/", import.meta.url), new URL(".next/static/", standalone), { recursive: true });
process.env.HOSTNAME = "127.0.0.1";
process.env.PORT = values.port;
await import(new URL("server.js", standalone).href);
