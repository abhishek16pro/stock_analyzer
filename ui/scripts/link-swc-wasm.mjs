// Windows Application Control on this machine blocks Next's native SWC binary (.node).
// Next then falls back to the WebAssembly build, which it looks for under node_modules/next/wasm/.
// Copy the installed @next/swc-wasm-nodejs package there so the fallback works offline.
import { cpSync, existsSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
try {
  const src = dirname(require.resolve("@next/swc-wasm-nodejs/package.json"));
  const dest = join(dirname(require.resolve("next/package.json")), "wasm", "@next", "swc-wasm-nodejs");
  if (!existsSync(join(dest, "wasm_bg.wasm"))) {
    cpSync(src, dest, { recursive: true });
    console.log("Linked SWC wasm fallback into", dest);
  }
} catch (e) {
  console.warn("SWC wasm fallback not linked:", e.message);
}
