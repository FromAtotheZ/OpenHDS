// Runs the code of the patcher page (tools/patcher.html, or a page made by `fwpatch.py page`) on files, with Node:
//
//     node patcher_node.js PAGE.html Scope.upp PATCH OUT.upp [CHOICE] [--forced VERSION]
//
// PATCH "-": the patches inside the page.
//
// CHOICE: when OWON's file fits more than one patch in the page (the HDS272 V8 file makes the HDS272 and the HDS272S
// packages), the name of the one to make, or a part of one name only. --forced VERSION: make a forced file, for a
// scope whose About page shows VERSION, a newer one than the file's (the page's forceFile). This is how
// tools/test_fwpatch.py compares the page with fwpatch.py, and it works as a patcher for whoever has Node and no
// Python. Exit 0 and the file written, or exit 1 and "Not done. ..." (nothing written).
"use strict";
const fs = require("fs");

const args = process.argv.slice(2);
let scopeVersion = null;
const at = args.indexOf("--forced");
if (at >= 0) scopeVersion = args.splice(at, 2)[1] || "";
const [page, stockPath, patchPath, outPath, choice] = args;
if (!outPath) {
  console.log("usage: node patcher_node.js PAGE.html Scope.upp PATCH|- OUT.upp [CHOICE] [--forced VERSION]");
  process.exit(2);
}
const html = fs.readFileSync(page, "utf8");
const part = (id) => new RegExp(`<script id="${id}">([\\s\\S]*?)</script>`).exec(html)[1];
const api = new Function(part("logic") + "\nreturn { applyPatch, pickPatch, describePatch, fromBase64, forceFile, uppNames, decode, PatchError };")();
const EMBEDDED = new Function(part("embedded") + "\nreturn EMBEDDED;")();

(async () => {
  try {
    let patches;
    if (patchPath === "-") {
      if (!EMBEDDED) throw new api.PatchError("This page has no patch in it: give a patch file.");
      patches = (Array.isArray(EMBEDDED) ? EMBEDDED : [EMBEDDED]).map(api.fromBase64);
    } else patches = [new Uint8Array(fs.readFileSync(patchPath))];
    const stockFile = new Uint8Array(fs.readFileSync(stockPath));
    const r = await api.applyPatch(stockFile, await api.pickPatch(stockFile, patches, choice));
    if (scopeVersion !== null) r.out = api.forceFile(r.out, scopeVersion);
    fs.writeFileSync(outPath, r.out);
    console.log(api.describePatch(r.meta, r.ops));
    console.log(`wrote:    ${outPath}  (${r.out.length.toLocaleString("en-US")} bytes, checked)`);
    if (scopeVersion !== null) {
      console.log(`forced:   the file's version is ${api.uppNames(api.decode(r.out))[1]}: a scope of this model takes it whatever version it runs.`);
      console.log("          Only for a scope that shows a newer version with the same first number.");
    }
  } catch (e) {
    if (!(e instanceof api.PatchError)) throw e;
    console.log("Not done. " + e.message);
    process.exit(1);
  }
})();
