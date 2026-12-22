// Run with node tests/library.cjs. Only local JavaScript and Node built-ins are used.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const file = path.join(__dirname, "..", "src", "researchgraph", "web", "library.js");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(file, "utf8"), context);
const paper = (id, keys, topics, score) => ({
  paper_id:id, title:'=SUM(1,2)"\nnext', authors:[" @unsafe"], topics, score, keywords: keys,
  abstract:"do not export", day:"2026-06-02", version_no:1, url:null
});
const main = paper("A",["alpha","alpha","beta"],["one"],8);
const same = paper("B",["alpha"],["two"],1);
const related = paper("C",[],["one"],14);
const other = paper("D",[],["two"],21);
const result = [main,same,related,other];
const hot = context.hotTerms(result);
assert.equal(JSON.stringify(hot),JSON.stringify([["alpha",2],["beta",1]]));
const neighbors = context.relatedPapers(result,main);
assert.equal(neighbors.map(e=>e.paper.paper_id).join(","),"B,C");
assert.equal(neighbors[0].terms.length,1);
assert.equal(neighbors[1].terms.length,0);
const csv = context.readingList(result,true);
assert.equal(csv.charCodeAt(0),0xfeff);
assert.equal(csv.trimEnd().split("\r\n").length,5);
assert.ok(csv.includes("\"'=SUM(1,2)\"\" next\""));
assert.ok(csv.includes("\"' @unsafe\""));
assert.ok(!csv.includes("do not export"));
assert.ok(csv.includes("虚构演示"));
console.log("Keyword counts, graph ranking, CSV quoting and formula guards passed.");
