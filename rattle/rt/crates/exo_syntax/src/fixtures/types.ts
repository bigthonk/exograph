export default interface DI { z: Z }
export type { T1, T2 as T3 };
export { type T4, v5 as v6 } from "m6";
import type * as NSI from "m7";
import { type default as D8, type X8 as Y8 } from "m8";
export import EI = NS.Foo;
type G = Array<Record<string, Map<K, V>>>;
type F2 = (a: A, b: B) => (c: C) => D;
type O = { [key: string]: V2; (x: X): Y; new (x: X3): Y3; readonly r: R; -readonly [K in keyof T]-?: T[K]; method?(): M; };
type C3 = A extends B ? C : D;
type L = typeof a.b.c<T9> | keyof typeof e | readonly string[] | (new () => N);
type Acc = T[number]["x"][K2];
type AbsCtor = abstract new (...a: any[]) => object;
type Getter = { get x(): GX; set x(v: SX) };
type Pred = (x: any) => x is PX;
type Opt = [A?, ...B[]];
type Tm = `a${Lowercase<S1>}b${S2}`;
type Imp = import("./mod").Foo;
let a1: typeof import("./mod2");
interface Call { <T>(x: T): T; method<U>(this: Call, y: U): void; readonly [i: number]: Item }
interface Weird extends Array<W1>, ns.Other<W2> { a: A; b(): B }
for (const k in obj as Rec) {}
const big = 1n as bigint;
let a: A.B.C;
let b: A.B.C.D<E>;
let c: A.B;
type X = A.B.C | D.E.F.G;
function f(x: P.Q.R): S.T.U {}
const d = unwrap(iss.inst?._zod.def?.error?.(iss as never)) ?? 1;
const e = a?.b?.(1) + a.b?.c(2) + a?.b.c?.d(3) + x?.(4) + a?.[0]?.(5) + a.b?.[1](6);
type FM<FnUnion, Args extends GF['Args']> = FnUnion extends infer Fn extends GF ? MFA<Fn, Args> : false;
type I2 = T extends [infer H extends string, ...infer R] ? H : never;
const a = f(x as A.B1, y as A.B2);
const b = [x as A.B3, x as A.B4];
const d = x as A.B7
const e = x as A.B8 || y;
const r = x as A.B21, s = 1;
foo(x as A.B22);
x = y as A.B23;
if (x as A.B.C24) {}
while (x as A.B.C25) {}
const t = a[x as A.B.C26];
const u = f(a)(x as A.B.C27);
const v = new F(x as A.B.C28);
const w = f<T>(x as A.B.C29);
const z = (x as A.B.C30, y as A.B.C31);
const y1 = x as A.B.C.D32;
const y2 = [x as A.B.C33];
const y3 = { k: x as A.B.C34 };
r1(await f1<A1, B1>(x));
await f2<A2, B2>(x);
const c = [await f3<A3, B3>(x)];
const d = (await f4<A4, B4>(x));
r5(await f5<M<A5, B5>>(x));
r6(await f6<A6>(x));
r7(1, await f7<M<A7>>(x));
x = await f8<A8, B8>(x);
r9(!f9<A9, B9>(x));
r10(await f10<A10, B10>(x), 1);
return await f11<A11, B11>(x);
const e = { k: await f12<A12, B12>(x) };
r13(y, await f13<A13, B13>(x));
r14(f14<A14, B14>(x));
function after() {}
const trailing = 1 // inside the declaration in TypeScript too
/* and a block comment after it changes nothing here */
type Trailing = string /* inside */ // also inside
namespace Trailed {} // inside
declare function trailed(): void // inside
interface NotTrailed {} // outside
const picked = cond ? <T>(value: T): T => value : other
const chained = await db.collection<Doc>(NAME).aggregate<{ n: number }>([]);
const sole = wrap(await parse<Record<string, unknown>>(request));
const second = wrap(1, await parse<Record<string, unknown>>(request));
class Fields {
  private debug?;
  later: Later;
  entries: () => Iter<[string, Value]>
  [Symbol.iterator]: () => Iter<[string, Value]>
  [key: string]: Indexed
}
@injectable()
class Plain {}
export = class Exported {};
