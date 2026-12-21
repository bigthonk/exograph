// doc d
export default function named(a, b = f()) { return 1 }
export const a1 = 1, a2 = () => 2;
// doc b
export const b = 1;
const c = 1
let d = function inner() {}, e = class K { m() {} };
for (let i = 0; i < 3; i++) { g(i) }
for (const k of ks) { let inblock = 1; }
for (var v in vs) {}
const { p, q: r } = obj, [s, t] = arr;
const fa = async (x) => x + h(x);
const fb = x => { return x };
const fc = (function () {});
const fd = function () {}.bind(this);
const fe = async function* gen() {};
var ff = a ? () => 1 : 2;
const o = {
  // doc m
  m(x) { return x },
  get g() { return 1 },
  async *ag() {},
  'str'() {},
  [comp.key]() {},
  42() {},
  k: function kk() {},
  arrow: () => {},
  async,
  get,
};
function outer() {
  const local = 1;
  const lf = () => {};
  function nested() {}
  // doc on statement
  const lo = { om() {} };
  // doc expr
  call({ om2() {} });
  exports.inside = function () {};
}
class A extends mixin(B) {
  static s = 1;
  static sm() {}
  'quoted'() {}
  [computed]() {}
  #priv() {}
  get = 1;
  static async *gen() {}
  f1 = function () {};
  f2 = async () => {};
  f3
  f4 = g()
  static { init(); }
  set v(x) {}
}
const B2 = class extends A.B.C {};
x = class Named { nm() {} };
call(class { anon() {} });
module.exports.me = async function () {};
module.exports = function () {};
exports.arrow = (a) => a;
exports['x'] = function () {};
A.prototype.pm = function () { return this.x() };
A.B.prototype.pm2 = function () {};
this.t = function () {};
if (x) { exports.cond = function () {}; var inif = 1; }
label: for (;;) {}
// A comment before a `;` on a later line is inside the declaration.
const early = 1
// between
;[early].map(String)
const trailing = 2 // inside the declaration: the span is the name's
function ended() {} // inside the function
class Ended {} // inside the class
let counter = 0
counter++
const afterPostfix = counter
const {
  // A default inside a pattern is read.
  pick = () => choose(1),
} = options
const several = 1,
  // Its own comment.
  documented = 2
const made = new (factory()).Thing(1), other = new table[key](2)
const text = `a ${fn(`b ${deep(1)}`)} c`
const settled = await (pending).then(done)
const waited = await (pending)
null.test(); true.valueOf()
if (x) y()
else if (z) {
  w()
} else { v() }
try { risky() } catch { recover() } finally { cleanup() }
const re = /[/]\/(group)/g.test(s) ? a / b / c : d
const el = <Wrapper a="1" b={render(<Inner {...rest} />)}>text {call()} <b>bold</b> <></> </Wrapper>
const Arrow = () => <Frag.Part />
const Empty = () => <></>
