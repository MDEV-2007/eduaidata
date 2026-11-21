// Checks the Uzbek dictionary: no empty or duplicate entries, Uzbek apostrophes are the
// typographic ones (o‘ g‘ ’), and every string passed to tr("...") has a translation.
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "src");
const dictSource = readFileSync(path.join(root, "lib", "i18n.ts"), "utf8");
const body = dictSource.slice(dictSource.indexOf("const uz"), dictSource.indexOf("};\n\nconst DICTIONARIES"));
const entry = /^\s*("(?:[^"\\]|\\.)*")\s*:\s*\n?\s*("(?:[^"\\]|\\.)*")/gm;
const dict = new Map();
const problems = [];
for (const m of body.matchAll(entry)) {
  const key = JSON.parse(m[1]);
  const value = JSON.parse(m[2]);
  if (dict.has(key)) problems.push(`duplicate key: ${key}`);
  if (!value.trim()) problems.push(`empty translation: ${key}`);
  if (/[oOgG]'/.test(value)) problems.push(`ASCII apostrophe (use o‘ / g‘): ${value}`);
  dict.set(key, value);
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : /\.tsx?$/.test(name) ? [full] : [];
  });
}
let calls = 0;
for (const file of walk(root)) {
  for (const m of readFileSync(file, "utf8").matchAll(/\btr\(("(?:[^"\\]|\\.)*")\)/g)) {
    calls += 1;
    const key = JSON.parse(m[1]);
    if (!dict.has(key)) problems.push(`no translation for tr(${m[1]}) in ${path.relative(root, file)}`);
  }
}
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log(`i18n ok: ${dict.size} Uzbek entries, ${calls} tr() calls, all translated.`);
