import type Def from "m1";
import { type A1, B1 as C1 } from "m2";
import fs = require("fs");
import Alias = NS.Inner;
export type { T1, T2 as T3 } from "m3";
export * as ns from "m4";
export = fs;
export as namespace Lib;
declare global { interface Window { x: number } }
declare module "ambient" { export function af(a: string): void; }
declare module "bare";
declare const dc: number, dd: string;
declare let dl: Foo.Bar<Baz>;
export declare function edf<T extends Base = Def>(a: T, ...rest: Array<T>): asserts a is Sub;
declare class DC<T> extends Base<T> implements I1, NS.I2<T> { m(): void; p: P; static s?: S; [k: string]: Idx; constructor(a: A); }
export abstract class AC { abstract am(x: X): Y; abstract ap: AP; protected abstract get ag(): AG; private pf!: PF; readonly rf = new RF<Arg>(); declare df: DF; override om(): void {} accessor acc = 1; }
namespace A.B.C { export const inner = 1; function nf() {} }
module Old { var v = 2 }
const enum CE { A = 1 << 2, B = f(), "s" = 3, C }
interface I<T, U extends keyof T = never> extends J<T>, K.L {
  readonly p: P1;
  q?: Q1 | Q2[];
  m<V>(a: V, b?: W): R;
  (call: C1): C2;
  new (ctor: N1): N2;
  [index: string]: Ix;
  get acc(): Acc;
  set acc(v: Acc);
  'quoted': string;
  fnp: (x: F1) => F2;
  obj: { nested: N3; nm(y: N4): N5 };
}
type Alias1 = string | number | undefined | null | void | never | unknown | any | object | symbol | bigint | boolean;
type Fn = <G>(a: G, b: typeof val.x) => a is G;
type Ctor = new (...args: any[]) => Inst;
type Cond<T> = T extends (infer U)[] ? U : T extends Promise<infer V> ? V : never;
type Mapped<T> = { readonly [K in keyof T]?: T[K] extends Function ? never : Wrap<T[K]> };
type Tuple = [first: A, second?: B, ...rest: C[]];
type Tmpl = `prefix-${Str}`;
type Lit = 'a' | 1 | -1 | true | typeof import("mod") | import("mod2").Thing;
type ObjT = { a: OA; m(x: OM): void; readonly [k: string]: OI };
type Q = NS.A.B<C>["key"][number];
type KU = keyof typeof obj | unique symbol | this;
function over(a: string): void;
function over(a: number): void
function over(a: any): void {}
function gen<T, const U extends readonly unknown[]>(this: Win, a: T, { b, c }: Opts = {}, [d]: [D]): a is T { return a as unknown as T; }
const v1: Map<string, V1> = new Map<string, V1>(), v2 = <V2>cast, v3 = y satisfies V3;
let v4!: V4;
var v5: V5
const arrow = async <T,>(a: T, b?: B2): Promise<R2<T>> => a!.b!.c();
const call = f<T1, T2>(x) + a.b<T4>() + (c < d) + new N<T5>;
const cmp = a < b && c > d;
class K<T> { constructor(private readonly api: Api, public x?: X1) {} method<M>(a: M): asserts a {} prop: P2 = 1; fn = (a: FA): FR => a; static async *gen(): AsyncGenerator<G1> {} }
function f1(a = <T,>(x: T) => x, b: (c: C) => D = (c) => c as D) {}
for (const x of xs as X[]) {}
try {} catch (e: unknown) {}
let u = obj!.prop!.call<T>()!;
enum E2 { X }
label: for (;;) {}
export default interface DI { z: Z }
const v1 = x + a.b<T1>();
const v2 = x + f<T2>(1);
const v3 = x || f<T3>(1);
const v4 = !f<T4>(1);
const v5 = await f<T5>(1);
const v6 = g(x, a.b<T6>());
const v7 = x ? f<T7>() : h<T8>();
const v8 = x * f<T9>() + 1;
const v9 = x && a.b.c<T10>("/url");
const v10 = typeof f<T11>();
const v11 = x as Y + f<T12>();
const v12 = x == f<T13>();
const v13 = x < f<T14>();
const v14 = x ?? f<T15>();
const v15 = -f<T16>();
const v16 = x instanceof f<T17>();
const v17 = [...f<T18>()];
const v18 = x.y + new F<T19>();
const c1 = g<T3>`tpl`;
const c2 = a.b<T4>();
const c3 = a.b.c.d.e<T5>(1);
const c4 = f<T6>;
const c5 = new A.B<T7>(1);
const c6 = x! + y!.z() + w!();
const c7 = (p as P1).q() + (<P2>p).r();
const c8 = a < b > (c);
const c9 = this.http.get<R1[]>("/api/items", opts);
const c10 = router.get<R2>("/route/:id", handler);
export declare const edc: EDC;
export declare function edf2(): void
// trailing
interface TI { a: A } // after interface
type TA = B // after alias
enum TE { A } // after enum
namespace TN { } // after ns
function sig(): void // after sig
@Component({ selector: "x", providers: [provide(Foo)] })
export class Deco {
  @Input() name: string;
  @Output() change = new EventEmitter<string>();
  @HostListener("click", ["$event"]) onClick(e: Event) {}
  constructor(@Inject(TOKEN) private readonly tok: Tok, public pub = 1) {}
  m?(): void;
  over(a: string): void;
  over(a: number): void;
  over(a: any): void { }
  get g(): G { return 1 }
  set g(v: G) { }
  static [Symbol.iterator]<T>(): Iterator<T> { }
  private handler = (e: E1): void => { use(e) };
  method(cb: { run(x: X1): void; prop: P3 }): void {}
  x = <T,>(a: T) => a;
  y: Array<{ k: K1 }> = [];
}
class Impl implements I1 { }
class Gen<T extends Base> extends mixin(Other)<T> implements I2<T> { }
class Gen2 extends ns.Base<A1, B1> { }
declare namespace DN.Sub { function inner(): void; const v: V; class C { } interface II { } type TT = 1; enum EE { } }
declare module M2 { }
const obj = { m<T>(a: T): R3 { return a }, get g(): G2 { return 1 }, arrow: (a: A2): R4 => a, async *gen(): AsyncGenerator<G3> {} };
function outer() { type Local = L1; interface LI { p: LP; m(): void } const lc: LC = 1; enum LE { Z } function sig2(): void; }
const fe = function <T>(a: T): R5 { return a };
const fe2 = function named(a: A3): R6 { return a }.bind(this);
let tuple: [a: T1, b?: T2] = [1], fnv: (cb: (e: Err) => void) => void, u1: unique symbol;
function assertIsX(this: Foo, v: unknown): asserts v is X2 {}
function assertThis(): asserts this {}
abstract class AB { accessor aa: AA; static { init() } protected constructor(); private static readonly rs: RS = 1; public async am<T>(): Promise<T>; }
export default abstract class DAC { }
