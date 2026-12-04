// Runs the code of the patcher page (tools/patcher.html, or a page made by `fwpatch.py page`) on files, with Node:
//
//     node patcher_node.js PAGE.html Scope.upp PATCH OUT.upp        PATCH "-": the patch inside the page
//
// It is how tools/test_fwpatch.py compares the page with fwpatch.py, and it works as a patcher for whoever has
// Node and no Python. Exit 0 and the file written, or exit 1 and "Not done. ..." (nothing written).
"use strict";
const fs = require("fs");

const [page, stockPath, patchPath, outPath] = process.argv.slice(2);
if (!outPath) {
  console.log("usage: node patcher_node.js PAGE.html Scope.upp PATCH|- OUT.upp");
  process.exit(2);
}
const html = fs.readFileSync(page, "utf8");
const part = (id) => new RegExp(`<script id="${id}">([\\s\\S]*?)</script>`).exec(html)[1];
const api = new Function(part("logic") + "\nreturn { applyPatch, pickPatch, describePatch, fromBase64, PatchError };")();
const EMBEDDED = new Function(part("embedded") + "\nreturn EMBEDDED;")();

(async () => {
  try {
    let patches;
    if (patchPath === "-") {
      if (!EMBEDDED) throw new api.PatchError("This page has no patch in it: give a patch file.");
      patches = (Array.isArray(EMBEDDED) ? EMBEDDED : [EMBEDDED]).map(api.fromBase64);
    } else patches = [new Uint8Array(fs.readFileSync(patchPath))];
    const stockFile = new Uint8Array(fs.readFileSync(stockPath));
    const r = await api.applyPatch(stockFile, await api.pickPatch(stockFile, patches));
    fs.writeFileSync(outPath, r.out);
    console.log(api.describePatch(r.meta, r.ops));
    console.log(`wrote:    ${outPath}  (${r.out.length.toLocaleString("en-US")} bytes, checked)`);
  } catch (e) {
    if (!(e instanceof api.PatchError)) throw e;
    console.log("Not done. " + e.message);
    process.exit(1);
  }
})();
