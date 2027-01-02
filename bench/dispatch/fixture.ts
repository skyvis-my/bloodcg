// Node's type stripping keeps the source byte positions used by the index.
interface Handler { run(): string }
class Base {
  run() { return "base"; }
  forward() { return this.run(); } // site virtual
}
class Derived extends Base {
  run() { return "derived"; }
}
class Alternate {
  run() { return "alternate"; }
}
function direct() { return "direct"; }
function callback() { return "decoy"; }
function invoke(callback: () => string) {
  return callback(); // site callback
}
function dispatch(item: Handler) {
  return item.run(); // site interface
}
function computed(item: Handler, key: keyof Handler) {
  return item[key](); // site computed
}
function literal(item: Handler) {
  return item["run"](); // site literal
}
function optional(item?: Handler) {
  return item?.run(); // site optional
}
function callHelper(item: Handler) {
  return item.run.call(item); // site call
}
function applyHelper(item: Handler) {
  return item.run.apply(item, []); // site apply
}
function bound(item: Handler) {
  const saved = item.run.bind(item);
  return saved(); // site bound
}
function simple() {
  return direct(); // site control
}
function concrete() {
  const instance = new Derived();
  return instance.run(); // site concrete
}
function inherited() {
  return superCall(); // site control2
}
function superCall() { return "helper"; }
const observed: Record<string, string[]> = {};
function record(site: string, result: string | undefined) {
  if (result !== undefined) (observed[site] ??= []).push(result);
}
const base = new Base();
const derived = new Derived();
for (const item of [base, derived, new Alternate()]) {
  record("interface", dispatch(item));
  record("computed", computed(item, "run"));
  record("literal", literal(item));
  record("optional", optional(item));
  record("call", callHelper(item));
  record("apply", applyHelper(item));
  record("bound", bound(item));
  record("callback", invoke(item.run));
}
record("optional", optional());
for (const item of [base, derived]) record("virtual", item.forward());
record("concrete", concrete());
record("control", simple());
record("control2", inherited());
console.log(JSON.stringify(observed));
