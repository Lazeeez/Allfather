import { readFileSync } from "node:fs";
import { chunkUniversal } from "../../web/src/engine/universal.ts";

const input = JSON.parse(readFileSync(0, "utf8"));
const out = {};
for (const item of input) {
  out[item.path] = chunkUniversal(item.source, item.path).map((c) => ({
    qualname: c.qualname,
    kind: c.kind,
    line: c.line,
    text: c.text,
  }));
}
process.stdout.write(JSON.stringify(out));
