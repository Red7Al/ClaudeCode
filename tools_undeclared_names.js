// Every identifier in the page's scripts must resolve to a declaration that encloses it, or to a browser global.
// Run by test_js_behaviour.py:  node --expose-internals tools_undeclared_names.js <file.js> [...]
// Files share one top-level scope, as <script> tags do. Prints [{name,file,line}]. Uses Node's own acorn parser,
// so no package is installed. A genuine browser global reported here belongs in BROWSER below.
const fs = require("fs");
const acorn = require("internal/deps/acorn/acorn/dist/acorn");
const BROWSER = new Set(("Array Blob Boolean Date Error FileReader FormData Image Infinity Intl JSON Map Math NaN Number Object " +
  "Promise RegExp Set String Symbol URL URLSearchParams WeakMap AbortController Event CustomEvent MutationObserver ResizeObserver " +
  "IntersectionObserver alert atob btoa cancelAnimationFrame clearInterval clearTimeout confirm console decodeURIComponent " +
  "document encodeURIComponent encodeURI fetch getComputedStyle history isFinite isNaN localStorage location matchMedia " +
  "navigator parseFloat parseInt performance prompt requestAnimationFrame sessionStorage setInterval setTimeout " +
  "undefined window arguments globalThis module structuredClone crypto TextDecoder TextEncoder Uint8Array queueMicrotask CSS " +
  "Uint32Array innerWidth screen").split(" "));
const FN = /^(FunctionDeclaration|FunctionExpression|ArrowFunctionExpression)$/;
const kids = n => Object.keys(n).filter(k => k !== "type").flatMap(k => [].concat(n[k])
  .filter(c => c && typeof c.type === "string").map(c => [k, c]));
function names(p, out) {
  if (!p) return;
  if (p.type === "Identifier") out.add(p.name);
  else if (p.type === "ObjectPattern") p.properties.forEach(q => names(q.value || q.argument, out));
  else if (p.type === "ArrayPattern") p.elements.forEach(q => names(q, out));
  else if (p.type === "AssignmentPattern") names(p.left, out);
  else if (p.type === "RestElement") names(p.argument, out);
}
function hoistVar(n, out) {
  if (n.type === "VariableDeclaration" && n.kind === "var") n.declarations.forEach(d => names(d.id, out));
  kids(n).forEach(([, c]) => { if (!FN.test(c.type)) hoistVar(c, out); });
}
function lexical(list, out) {
  list.forEach(s => {
    if (!s) return;
    if (s.type === "VariableDeclaration") s.declarations.forEach(d => names(d.id, out));
    else if (s.type === "FunctionDeclaration" || s.type === "ClassDeclaration") out.add(s.id.name);
  });
}
function declared(n) {
  const out = new Set();
  if (FN.test(n.type)) { n.params.forEach(p => names(p, out)); if (n.id) out.add(n.id.name); hoistVar(n.body, out); }
  else if (n.type === "BlockStatement" || n.type === "StaticBlock") lexical(n.body, out);
  else if (n.type === "SwitchStatement") n.cases.forEach(c => lexical(c.consequent, out));
  else if (n.type === "ForStatement") lexical([n.init], out);
  else if (n.type === "ForInStatement" || n.type === "ForOfStatement") lexical([n.left], out);
  else if (n.type === "CatchClause") names(n.param, out);
  else if (n.type === "ClassExpression" && n.id) out.add(n.id.name);
  return out;
}
const trees = process.argv.slice(2).map(f => ({ f, t: acorn.parse(fs.readFileSync(f, "utf8"), { ecmaVersion: "latest", locations: true }) }));
const top = new Set();
trees.forEach(({ t }) => { lexical(t.body, top); hoistVar(t, top); });
(function onWindow(n) {
  if (n.type === "AssignmentExpression" && n.left.type === "MemberExpression" && !n.left.computed && n.left.object.name === "window") top.add(n.left.property.name);
  kids(n).forEach(([, c]) => onWindow(c));
})({ type: "Root", body: trees.map(x => x.t) });
const bad = [];
trees.forEach(({ f, t }) => (function walk(n, chain) {
  if (n.type === "Identifier") {
    if (!BROWSER.has(n.name) && !top.has(n.name) && !chain.some(s => s.has(n.name)))
      bad.push({ name: n.name, file: f.split(/[\\/]/).pop(), line: n.loc.start.line });
    return;
  }
  const next = n.type === "Program" ? chain : chain.concat([declared(n)]);
  kids(n).forEach(([k, c]) => {
    if (k === "property" && n.type === "MemberExpression" && !n.computed) return;
    if (k === "key" && !n.computed && /^(Property|MethodDefinition|PropertyDefinition)$/.test(n.type)) return;
    if (k === "label" || n.type === "MetaProperty") return;
    walk(c, next);
  });
})(t, []));
console.log(JSON.stringify(bad));
