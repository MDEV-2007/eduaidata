// Fails the installer build when the dashboard's desktop export is missing or is a web build.
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const out = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "dashboard", "out");
const required = ["index.html", path.join("desktop", "index.html"), path.join("desktop", "sync", "index.html")];
const missing = required.filter((file) => !existsSync(path.join(out, file)));
if (missing.length > 0) {
  console.error(`Desktop UI export missing (${missing.join(", ")}). Run: npm --prefix ../dashboard run build:desktop`);
  process.exit(1);
}
console.log("Desktop UI export found.");
