/* outer /* inner fn fake1() {} */ still comment fn fake2() {} */
fn real1() {}
fn raw() -> &'static str { r#"quote " and fn fake3() {} "# }
fn raw2() -> &'static str { r##"has "# inside fn fake4() {}"## }
fn bytes() -> &'static [u8] { b"fn fake5() {} \" }" }
fn raw_bytes() -> &'static [u8] { br#"} fn fake6() {"# }
fn c_str() -> &'static core::ffi::CStr { c"} fn fake7() {" }
fn chars() -> [char; 6] { ['{', '}', '\'', '"', '\u{7b}', '\\'] }
fn byte_chars() -> [u8; 3] { [b'{', b'\'', b'"'] }
fn lifetimes<'a, 'b: 'a>(x: &'a str, y: &'b str) -> &'a str { 'outer: loop { break 'outer x; } }
fn numbers() -> f64 { 1.0e-3 + 0x1F as f64 + 1_000.5 + 2. + 1f32 as f64 + (1..2).len() as f64 + 0.max(1) as f64 }
fn escapes() -> &'static str { "a \" b \\" }
fn after_escapes() {}
#[cfg(test)]
#[allow(clippy::all, reason = "fn fake8() {}")]
fn attributed() {}
#![allow(dead_code)]
#[doc = r#"fn fake9() {}"#]
struct Documented;
macro_rules! odd {
    ($x:expr) => { fn fake10() { $x } };
    (@inner $($t:tt)*) => { struct Fake11; };
}
odd!(fn fake12() {});
odd! { struct Fake13; impl Fake13 { fn fake14() {} } }
fn uses_macro() { let v = vec![1, 2]; odd![v.len()]; println!("{}", helper(1)); }
fn helper(x: u32) -> u32 { x }
// line comment with /* no block
fn after_line_comment() {}
/// doc with */ and " quote
fn after_doc() {}
//! inner doc mid-file
fn after_inner() {}
/** block doc */
fn block_documented() {}
fn generic_cmp<T: PartialOrd>(a: T, b: T) -> bool { a < b && b > a }
fn shifts(a: u32) -> u32 { a << 2 >> 1 }
fn closures() { let f = |x: u32| -> u32 { x + 1 }; let g = || 1; f(g()); }
fn r#match(r#type: u32) -> u32 { r#type }
fn labels() { 'a: for _ in 0..1 { continue 'a; } }
fn ch() -> char { 'a' }
fn lt_in_generic(x: Box<dyn Fn(&'static str) -> &'static str + 'static>) {}
mod nested { pub mod deeper { pub fn leaf() {} } }
impl nested::deeper::Ty { fn orphan(&self) {} }
struct Holder; impl Holder { fn held(&self) {} }
const fn konst() -> u32 { 1 }
pub(crate) async unsafe fn many_words() {}
extern "C" { fn foreign(x: u32) -> u32; static FOREIGN: u32; }
unsafe extern "C" fn exported() {}
fn tail() -> u32 { if true { 1 } else { 2 } }
