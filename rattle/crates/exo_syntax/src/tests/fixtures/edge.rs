const _: () = ();
const X: u32 = { fn helper() -> u32 { 1 } helper() };
fn outer() {
    const IN: u32 = 1;
    static S: u32 = 1;
    type T = u32;
    struct Local { a: u32 }
    enum E { A = 1, B }
    impl Local { fn m(&self) {} const C: u32 = 1; }
    fn inner() {}
    macro_rules! m { () => {} }
    let c = || { fn in_closure() {} };
    println!("{}", { fn in_macro() {} 1 });
}
impl<T> Tr for [T] { fn slice_m(&self) {} }
impl Tr for &'a mut Foo<T> { fn ref_m(&self) {} }
impl Tr for a::b::Bar { fn path_m(&self) {} }
impl Tr for dyn Baz { fn dyn_m(&self) {} }
impl<T> Tr for (T,) { fn tup_m(&self) {} }
impl Tr for <A as B>::Out { fn q_m(&self) {} }
impl u32 { fn prim(&self) {} }
union U { a: u32, b: f32 }
pub(crate) unsafe extern "C" fn ffi() {}
unsafe impl Send for U {}
pub unsafe trait UT: Clone + a::Sync where Self: Sized { const K: u32; type A: Clone; fn r#type(&self); }
macro_rules! paren ( () => {} );
struct Unit;
struct Tup(u32, pub String) where u32: Copy;
struct W<T> where T: Clone { r#async: T }
enum G<T> { #[x] /** doc v */ V(T), S { f: Foo } }
// c1

#[attr]
fn gap_attr() {}
/* block */ fn same_line() {}
fn a() {} // trailing
fn b() {}
extern crate foo;
pub use a::{b, c::{self, d as e, *}};
use ::x::y;
use z as _;
static mut M: u32 = 0;
mod m2 { pub(in crate::x) fn vis() {} }
fn generic<const N: usize, T: Iterator<Item = Foo> + 'static>() -> [u8; N] where [u8; N]: Sized { [0; N] }
async fn af() { async move { fn deep() {} }; }
fn exprs(p: &mut dyn Fn(A) -> B, S { a, b }: S) -> impl Iterator<Item = a::C<D>> + '_ {
    let v: Vec<Foo> = Vec::<Bar>::new();
    let w = a::Vec::<Baz>::new();
    let z = foo::<Qux>(1);
    let y = x.iter().map(|q: &Q| q.len()).collect::<Vec<_>>();
    let u = self.a.b.c();
    let t = a.b.c();
    let s = a::b.c();
    let r = x.0.f();
    let q = (x).f();
    let p2 = Self(1);
    let o = Self::new();
    let n = <T as Tr>::make();
    let m = x as Wide as u8;
    let l = Self { a: 1 };
    let k = a::Lit { b: T::C };
    if let Some(Pat { a, .. }) = opt { g1() } else if x == Y { g2() }
    match v {
        E::A(x) | E::B(x) if cond(x) => h1(x),
        a::St { f } => { h2() }
        Ok(n) => S2 { n },
        _ => h3(),
    }
    for (i, P(j)) in it.enumerate() { h4(i) }
    while let Some(x) = it.next() { }
    let cl = move |a: A1, B2(b): B2| -> R1 { a };
    assert_eq!(a::b(1), self.c(2), x.d(3), e!(4), else(5), u32(6), x..f(7), Self(8), crate::g(9), y.z.w(10));
    x.await.f();
    f()?.g();
    "lit".len();
    1.max(2);
    T::Item::default();
    client.get("/v1/x");
    reqwest::Client::new().get("http://a.test/b").send();
    r.route("/a/:id", get(h));
    tonic("/pkg.Svc/Method");
    vec![E::<T>::new(), g5()];
    <T>::f2();
    let a: <T as Tr>::Out<U> = 1;
    let b: Foo<T>::Bar<V> = 2;
    let c: Box<dyn FnMut(A) -> a::B + Send> = 3;
    let arr: [Elem; len()] = [g6(); 3];
    return x.y::<T>().z;
}
#[get("/v1/a")]
#[actix_web::post("/v1/b")]
fn routed() {}
impl<T> Wrapper<T> where T: Bound { }
trait Tr2<T = Def>: Sup<T> { fn m() where Self: Sized; }
type Al<T: B1> = Vec<T>;
static ST: Lazy<Foo> = Lazy::new(|| Foo::default());
