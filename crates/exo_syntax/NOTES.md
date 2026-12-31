# exo_syntax

Definitions, unresolved references and package rows found in file contents, without a
grammar library. The Rust reference (`../../../../src/syntax`) parses with tree-sitter and
its C grammars; Rattle has no C, so each language here is a hand-written lexer with a
scanner on top. The output mirrors the reference's `sym`, `ref` and `dep` rows
(`docs/contract/shard-v1.sql`).

Status: Rust, Python, Go, JavaScript (with JSX), TypeScript, TSX, Java, C#, C, C++ and Ruby source,
the reference's `api` rows (routes and gRPC methods a file serves, from the walk and
from `.proto` and OpenAPI files), and all ten manifest formats of the reference:
`Cargo.toml`, `go.mod`, `package.json`, `pyproject.toml`, `requirements*.txt`,
`setup.cfg`, `pom.xml`, `*.csproj`, `Gemfile`, `*.gemspec`. Checked with cargo only
(`cargo test -p exo_syntax`: 142 tests, no warnings); not yet built with Rattle, and `specs/` and `proofs/` are empty.

Whoever caches rows by a rules version (exo_code's `RULES_VERSION`) must raise it for
the changes of 2026-12-19: rows and the `partial` flag changed for some Rust and Python
contents, and `go.mod` and `package.json` now give rows. And again for Go: `extract("go", ..)`
gave `Unsupported` before and gives rows now, and the same for `"javascript"`,
`"typescript"` and `"tsx"`. The JavaScript rows changed once more with the TypeScript
work (a comment inside a group no longer documents a symbol after the group).
And again for `"java"`, `"c_sharp"`, `"c"` and `"ruby"`, which gave `Unsupported` and give rows now;
with the C# work a comment directly after a byte order mark no longer starts a doc
run in any language (the reference does not count the mark as blank).
And once more for `"cpp"` (`.cc`, `.cpp`, `.cxx`, `.hpp`, `.hh`, `.hxx`), which gave
`Unsupported` and gives rows now. With the C++ work two readings of C changed: a `/*`
that is never closed is no comment (the grammar reads `/` and `*` as operators and
the rest as code), and a last line `#endif` without a line end is no error.
And once more for the `api` work and the seven new manifest readers (2026-12-19):
`Extracted` has `apis`, `iface` gives rows for `.proto`, `.yaml`, `.yml` and `.json`
contents, and `manifest` gives rows for formats that gave `Unsupported` (exo_code's
`RULES_VERSION` went from 5 to 6 for it).

## Public API

```rust
pub fn extract(language: &str, source: &[u8]) -> Result<Extracted, Error>;
pub fn extract_capped(language, source, max_syms: usize, max_refs: usize) -> Result<Extracted, Error>;
pub fn manifest(path: &str, source: &[u8]) -> Result<Vec<Dep>, Error>;
pub fn manifest_kind(path: &str) -> Option<&'static str>;
pub fn iface(path: &str, source: &[u8]) -> (Vec<Api>, Vec<Ref>);   // .proto, OpenAPI
pub fn normalized_route(path: &str) -> String;
pub fn routes_match(consumer: &str, provider: &str) -> bool;
pub fn route_is_specific(normalized: &str) -> bool;
pub fn grpc_method(text: &str) -> Option<(String, String)>;      // service, method
pub fn nests_too_deep(src: &[u8]) -> bool;
pub fn has_very_long_lines(src: &[u8]) -> bool;
pub fn signature_text(raw: &str) -> String;

pub struct Extracted { syms: Vec<Sym>, refs: Vec<Ref>, apis: Vec<Api>, partial: bool }
pub struct Api { local_id, kind: &str /* route, rpc */, role: &str /* provides */, name,
                 method: Option<&str>, source: &str /* annotation, openapi, proto */,
                 sym: Option<u32>, line: Option<u32> }                  // api
pub struct Sym { local_id, parent: Option<u32>, kind: SymKind, name, qname,
                 start_line, end_line, start_byte, end_byte,
                 signature: Option<String>, doc: Option<(u32, u32)> }   // sym
pub struct Ref { local_id, kind: RefKind, name, enclosing: Option<u32>,
                 line, start_byte, end_byte }                           // ref
pub struct Dep { local_id, ecosystem, role, package, version: Option<String>,
                 scope: Option<String>, line: Option<u32> }             // dep
pub enum SymKind  { Function, Method, Class, Struct, Enum, Interface, Trait, Module,
                    Type, Const, Var, Field, Macro }      // as_str(): the column's text
pub enum RefKind  { Call, ClientUrl, Import, Route, Type }  // as_str(): call, client_url, ...
pub enum Error    { UnknownLanguage, Unsupported(&'static str), NotUtf8, TooLarge,
                    NestsTooDeep, LongLines }
pub const LANGUAGES: [&str; 11];   // the reference's parser names
pub const SUPPORTED: [&str; 2];    // "python", "rust"
```

- `language` is the reference's parser name (`blob.lang`): `rust`, `python`, ... A name
  of `LANGUAGES` without a scanner gives `Unsupported(name)`; any other name
  `UnknownLanguage`. Detecting the language of a path is not in this crate.
- `local_id` is the row's position in its list. `parent` and `enclosing` are
  `Sym::local_id`s. Lines are 1-based; bytes are offsets into the content, end
  exclusive. `Sym::doc_start()` and `Sym::doc_end()` give the two doc columns.
- The four errors after `Unsupported` are the reference's `failed` parses: no rows.
  Broken source is not an error: what could be read is returned.
- `manifest` gives no rows for a path that is no manifest, and rows for every format
  of the reference: `provides` for the package the manifest declares, `requires` for
  each dependency, each with the line of its key. It no longer returns an error (a
  content that is not UTF-8 or over 4 MiB gives no rows, as in the reference); the
  `Result` is kept for the callers. `pypi.rs` reads `pyproject.toml` (PEP 621 and
  Poetry, with the TOML reader of `manifest.rs`), `requirements*.txt` and `setup.cfg`;
  `xmlman.rs` reads `pom.xml` and `*.csproj` with a small XML reader (the reference uses
  `quick-xml`); `gem.rs` reads `Gemfile` and `*.gemspec`.
- `api` rows come from the walk: a route that the scanners already gave as a `route`
  reference gives a row with its HTTP method and its normalised path, and the handler:
  the function under a route attribute or decorator, the function named as the handler
  argument (`get(handler)`, `HandleFunc("/p", h)`, `router.get("/p", h)`), or the
  method under a Spring mapping. `iface` gives the rows of an interface file: `rpc`
  rows for each `service`/`rpc` of a `.proto` and its `import`s as `import` references;
  `route` rows for each path and method of an OpenAPI document in YAML or JSON. exo_code
  runs it after the walk and appends its rows, as the reference does.
- Caps are the reference's: names 200 bytes, qualified names 1000, signatures 400 (cut
  with `…`), 50,000 symbols and 200,000 references a file, content 4 MiB, nesting 5000,
  lines 4096 bytes, mean line 200 bytes from 4096 bytes on; 20,000 `dep` rows, 200
  bytes a package or version, manifest nesting 64.

### Against exo_graph's input types

`exo_graph::SymFact`, `RefFact` and `DepFact` have the same fields in the same order,
with these differences, all of form:

| exo_graph | here | to convert |
|---|---|---|
| `kind: String` | `kind: SymKind` / `RefKind` | `kind.as_str()` gives the same thirteen and five strings |
| `doc_start`, `doc_end: Option<u32>` | `doc: Option<(u32, u32)>` | `doc_start()`, `doc_end()` |
| `BlobFacts { blob, syms, refs, deps }` | `Extracted` and a separate `Vec<Dep>` | the caller joins them and supplies `blob` |

Same in both: `local_id` from 0 in file order with no gaps; `parent` and `enclosing`
are local ids; `qname` joins the enclosing names with `.`; `Dep` has `role`
`provides`/`requires` and `ecosystem` `cargo`, `go` or `npm`. One thing exo_graph should know: a
symbol's `parent` may have a larger `local_id` than the symbol (an `impl` block above
its `struct`), as in the reference.

## What is extracted

Rules are the reference's (`walk.rs`, `lang_rust.rs`, `lang_python.rs`, `iface.rs`,
`manifest.rs`). In short:

**Rust symbols.** `fn` (a `method` inside an `impl` or `trait`, else `function`;
signatures without bodies too), `struct` and `union` (`struct`) with named fields
(`field`), `enum` with variants (`const`), `trait`, `type` (alias or associated),
`const` and `static` (`var`) outside function bodies, `mod` (`module`), `macro_rules!`
(`macro`). `impl Type` is a scope that makes no row: its members get the first
type-like symbol of that qualified name as parent. Spans exclude attributes;
signatures end before the body; the doc is the run of line-start comments directly
above (attributes may stand between; `//!` and trailing comments end a run).

**Rust references.** `use` imports, one per name (`as`, `*`, `self`, nested groups);
calls as written without generics (`round`, `util::round`, `self.price`, `x.len` for a
method of a name or one field of a name, `.len` for a method of anything else,
`name!` for a macro); calls inside macro token trees (a name directly before `(`);
type references in every type position (primitives, `Self` and associated-type binding
names excepted; a path is one reference), struct literals and patterns; `route` for
`#[get("/x")]` and `.route("/x", ..)`; `client_url` for the first string argument of an
HTTP client call and for any string that is a full gRPC method name.

**Python symbols.** `def` (`method` in a class) and `class`, from the first decorator
to the last statement of the block, with the grammar's rule for comments at a block's
end; `name = value` and `name: type` at module or class level as `const` (all
capitals), `var` or `field`. A docstring is the doc and wins over a comment above.

**Python references.** `import` and `from` imports (`a.b as c`, `.x.y`, `a.*`); calls
(`f`, `a.b.c` up to four parts from a name, `.name` otherwise), also in f-string
fields; type references for every name in an annotation, a `type` statement or a type
parameter; class bases; `route` for `@x.get("/p")`, `@x.route(..)`, `@x.api_route(..)`;
`client_url` as for Rust.

**Cargo.toml.** `provides name [version]` at the line of `name`; `requires` for
`dependencies`, `dev-dependencies` and `build-dependencies` at the root, in
`[workspace]` and in `[target.*]`, with `package =` renames, `optional = true` as scope
`optional`, and the line of the key (or of the `[dependencies.name]` header).

**go.mod.** Line by line, comments after `//` dropped: `module name` provides (quotes
taken off, no version); `require name version` and each two-word line of a
`require ( .. )` block require, scope `runtime`. As in the reference nothing else is
read: `require(` without the space, `replace` and `exclude` give nothing.

**package.json.** `provides name [version]` when `name` is a string; `requires` for the
string-keyed members of `dependencies` (`runtime`), `devDependencies` (`dev`),
`peerDependencies` (`runtime`) and `optionalDependencies` (`optional`), with the
version when it is a string. The text must be JSON as the reference's library
(serde_json) accepts it, with an object on top: otherwise no rows. `npm.rs` has its own
reader (a loop with a stack, at most 127 open brackets as in that library) which keeps
the members of the top object and of the objects directly in it, and the place of
every object key. Lines are found as the reference finds them, by the key's text: the
first key anywhere in the file that is written as the library would write the name
(`"name"` for `provides`, also when it stands in a nested object above), for a package
the first such key after the first key written as the section's name, and the
section's line (or 1) when the key is written another way (`"a\/b"`). A key given
twice counts once with its last value; rows of one line come in the order of the
package names, because the library keeps an object as a sorted map.

**The reference grammar's own readings, matched.** Each is in the tests with rows
taken from the reference binary:

- Rust `try!(expr)`: the grammar knows `try` only as a keyword; it steps over `try!`
  as an error and reads the group as an expression. No row for `try`, and the calls
  inside are read as code, not as a macro's tokens (`rustc.version`, `fs::metadata`
  with the span of the whole path).
- Rust `<const N: T = { expr }>`: the calls inside the block are calls.
- Rust `safe fn` and `safe static` in an `extern` block: the word is an error to the
  grammar; the symbol starts after it. After `pub` the word stays inside the symbol and
  its signature.
- Rust `if { a } != b::C {`: a block where a condition's operand is due is that
  operand, so the path before the body is no struct literal.
- Python `type(x).attr = value`: an assignment to an attribute of the class of `x`,
  which the grammar reads as a `type` statement (`type Left = Right`). The reference
  therefore gives `type` rows for both sides (`(x).attr`, and each name of the value)
  and no `call type`. **The reference is wrong about the meaning**: nothing here is a
  type, and the call of `type` is lost. Its rows are matched all the same, for
  agreement; the rule is one `=`, no comma, no `:` and a `(` directly after `type`.
- Python annotations: an attribute is one reference with all the text before it
  (`reg.get(K).Item`, `(p).q`), as the reference takes the text of the attribute node.

**`partial`, the reference's rule.** The reference stores `partial` when the tree has
any error node. Of the grammar's errors on real code, these can be told from the text
and are flagged here: `try!`; `safe` before a declaration; in a `macro_rules!`
definition a `$` that is not directly followed by a name or (with or without space) by
`(`; a negative number as a generic argument (`Ranged<-25, 25>`); `Name::<T>` as a
whole type; in a string or character literal `\x` without two hex digits and `\u`
without four hex digits or `{hex}` (so `"\u{4_e}"`); `~`, a backtick or a backslash
outside literals and comments (they are no tokens of the grammar, also not inside a
macro's tokens); an attribute on a later element of a tuple. Together with what was flagged before: unterminated literals and comments,
brackets that do not pair, a `const` without its `;`, a row cap.

### Go

As `lang_go.rs`: the `package` clause is a `module` that encloses nothing; functions;
methods as `Receiver.Name` (receiver through `*`, parentheses and type arguments; a
qualified receiver gives no parent); `type` specs as `struct`, `interface` or `type`,
with one `field` per field name and one `method` per interface method; `const` and
`var` names outside function bodies. A declaration with one spec and no comment in its
group spans from its keyword, otherwise each spec spans itself. References: imports
(`path`, `path as alias`), calls (`f`, `a.b.c` up to four names, `.name` otherwise),
every type name but the 22 predeclared ones (`pkg.Name` as one reference), routes
(`HandleFunc`, `Handle` or an HTTP method name called on something, a path first and a
second argument; Go 1.22 `METHOD /path` patterns kept as written), client URLs, gRPC
method strings.

Go tells a type from a value by where it stands, so the scanner knows the places:
declarations and signatures, composite literals (`T{`, `[]T{`, `map[K]V{`), `x.(T)`,
the cases of a type switch, the first argument of `new` and `make`. A `{` in the header
of `if`, `for`, `switch` or `select` opens the body unless the type before it is
written with brackets. Readings of the reference grammar that are followed because
real code meets them (each found by probing the grammar, each with a test):

- `N[T](x)` with exactly one argument is a conversion to the generic type `N[T]`: type
  references for `N` and `T` and no call, also for a map of functions
  (`handlers[name](w)`). With no or several arguments it is a call of an index (no
  reference) unless the brackets hold something that can only be a type (`p.T`,
  `[]T`, `A[B]`, two entries): then a call of `N` with type arguments.
- `N[A, B]`, `N[[]T]` alone, and two bracket pairs `N[..][..]` that together hold two
  qualified names, a nested `X[..]` or an unmistakable type, are generic types:
  `cache.items[key.Kind][key.Name]` gives three type references. `new[..]` and
  `make[..]` never are.
- `(*N[T])(x)` is a conversion.
- Comments before the first statement of a block or `case` belong to the block and
  document nothing.
- A `/*` that is never closed is a division and a star, and the file may parse.
- A function whose body is never closed, in a file that ends within it, ends with its
  signature; the rest stands outside it.
- Statements at the top of a file are not errors to the grammar.

`partial` is set for unterminated literals, brackets that do not pair, and a `package`
clause with more than a name on its line.

### JavaScript

As `lang_js.rs`, for the JavaScript grammar (which reads JSX). Symbols: function and
generator declarations; classes, also where a value stands when they have a name;
methods, and fields (a field bound to a function or an arrow is a method); a variable
bound to a function, an arrow or a class has that kind, and another variable outside
functions is `const` or `var` (`let` is `var`); methods of object literals are
functions; `exports.name = function`, `module.exports.name = ..` and
`Type.prototype.name = ..` (a method of `Type`) outside functions. Names are as
written: `#secret`, `'quoted'`, `[computed.key]`. A declaration spans from its
`export`; a declaration of one variable from its `const` to its `;`; one of several
variables spans itself. References: imports as `module#name`, `module#name as alias`,
`module#default as name`, `module#* as ns`, the bare module for a side-effect import,
`export .. from`, and `require`/`import()` (bound to a name or a pattern: as an
import of those names; otherwise the module); calls (`f`, `a.b.c` to four names with
`this` and `super`, `.name` otherwise, `a?.b`, `new`, tagged templates); JSX elements
with an upper-case name; `router.get("/path", ..)` as a route when the receiver is
named like a router; client URLs; the superclass as a type; gRPC method strings.

The lexer decides `/` (regular expression where a value is due, else division), keeps
a stack for templates and JSX, and hands the code inside `${..}` and JSX `{..}` to the
scanner as ordinary tokens. The scanner needs to know where an expression ends without
a `;`: `value_end` walks it by brackets and line breaks (a new line that starts with a
name, a literal or `{` after a finished operand ends it). Readings of the reference
grammar that are followed, each found by probing and each in `fixtures/edge.js`:

- A comment above a statement goes to the first symbol inside it, however deep
  (`// doc` above `register(function () { var x })` documents `x`); not for a bare
  block.
- A `//` comment on the last line of a declaration without `;` is inside the
  declaration to the grammar: a single `const x = 1 // note` then spans only `x = 1`,
  and a function or class declaration ends after such a comment. Not when a `/* */`
  comment follows it or a `}` comes next. A comment between a declaration and a `;` on
  a later line is inside too.
- `await (x).y()` and `await (f)()` are calls of something named `await`.
- A comment before the first argument makes the argument list start with the comment:
  no route, client URL or import is read from the string after it.
- `new (f()).Name()` and `new table[key]()` name no constructor.
- A variable in a `for (.. of ..)` head is no symbol; one in `for (let i = 0; ..)` is.
- A computed member name longer than 200 bytes gives no method, and what its
  functions declare belongs to the class.

`partial` is set for unterminated strings, templates, comments and JSX, and brackets
that do not pair.

### TypeScript and TSX

As the TypeScript arms of `lang_js.rs`. All of JavaScript, read by the same scanner
(`js_scan.rs`, with `ts` set), and the type syntax in `ts_scan.rs`. `"typescript"`
reads no JSX (`<T>x` is a cast); `"tsx"` reads both. Symbols added: `interface` with
its property signatures (`field`) and method signatures (`method`); type aliases
(`type`); enums and their members (`const`, named as written: `Tier."s"`);
`namespace A.B` and `module "x"` (`module`, named `A.B` and `x`); functions and
methods without a body (overloads, `abstract`, `declare`), each a row. References
added: a `type` row for every type name in a type position (`A.B.C` as one row),
`extends`, `implements`, type arguments of calls and of JSX tags, `import("m")` in a
type as an import, decorators as calls. Readings of the grammar that are followed,
found by probing and kept in `fixtures/edge.ts`, `types.ts` and `edge.tsx`:

- No `type` row for a type parameter where it is declared, nor for `any unknown never
  void string number boolean symbol object undefined null true false this`; `bigint`
  does give one, and so do the `K` of a mapped type and the `U` of `infer U`.
- A property signature is a `field` only directly in an interface. A method signature
  is a `method` where the innermost scope is a type, else a `function`; so also in an
  object type nested in an interface (`Deco.method.run`). Call, construct and index
  signatures give no symbol. `declare global { }` gives none; what is inside does.
- Spans: under `declare` a declaration starts at `declare`, not at `export`; a type
  alias includes its `;`, a function signature's signature includes an explicit `;`
  and a method signature's does not; `declare module "bare";` excludes the `;`. A
  decorated method starts after its decorators, a decorated field at them; a class
  decorated before `export` starts at the `@` and its decorator calls stand outside
  it, those of a class that is not exported inside it.
- The grammar's scanner puts every comment on the last line of a declaration without
  `;` inside the declaration (the JavaScript grammar: only a `//` comment that no
  `/* */` comment follows). Interfaces and enums end at their `}` all the same.
- `<`: after an operand it opens type arguments when a type list closes with `>` and
  `(`, a template or the end of the expression follows; else it compares. After a
  tighter operator (`-f<A>(x)`, `typeof`, `await` in some positions) the reference
  stores the types and no call. `f(await g<A, B>(x))` as a sole argument reads as two
  comparisons. In TSX `<T,>`, `<T extends U>`, `<const T>`, `<T>(..) =>` and, when no
  `</T>` follows, `<T>(..):` are type parameters; every other `<Name` where a value
  is due is an element.
- `x!` ends a call name (`y!.z()` is `.z`). `await (f)(x)` is a call of `await` to the
  JavaScript grammar only.
- `x as A.B.C` is `(x as A.B).C` to the grammar, which stores `type A.B`, except in
  the first entry of an array, an object literal or a parenthesis, and before `[`.
- `import x = require(..)`, `export =`, `export as namespace` and `export type { .. }`
  without `from` give nothing; `export = class Name { }` gives the class.

Types are the one place where the scanner recurses: `ty` and its helpers call each
other to `MAX_TYPE_DEPTH` 64, and a deeper type is stepped over by bracket pairing.
Where `<` or `(` might start a type, the reader tries it with `quiet` set (no rows)
and reports by the `bad` flag; what each try found is kept by token (`Memo`, an
open-addressed table; Rattle does have a `HashMap`,
`library/std/src/collections/hash_map/map.rt:22`, though this note once said not), without which nested function
or object types cost twice the work at each level.

### Java

As `lang_java.rs`. Symbols: classes, records (`class`), interfaces and annotation
types (`interface`), enums with their constants (`const`, the span with annotations,
arguments and body), methods and constructors (each overload a row; a method without
a body includes its `;`), annotation elements (`method`), fields (one row per
declarator, the whole declaration as span; `const` in an interface or annotation
type). References: imports as written (`a.b.*`, `static`); calls (`f`, `a.b.f` for a
receiver of at most three names, else `.f`), `new T(..)` as a call and a type; type
rows for every type name in a type position; `@XMapping("/p")` and
`@RequestMapping` as routes with the class-level prefix. `java_lex.rs` and
`java_scan.rs`: one loop over the tokens with a stack of frames, a look ahead where a
member or a statement may start, and ranges of tokens (types, declared names) that
the look ahead has read and the loop steps over. Readings of the grammar, found by
probing and kept in `fixtures/Edge.java` and `Patterns.java`:

- `var` is a type row. `(Bar) -w` is a cast only for a primitive type. `Outer<T>.Inner`
  is one row of that name. `new a.b.T<X>()` is a call `a.b.T` (spanning `<X>`), a type
  `a.b.T` and a type `X`.
- `Type.super.m()` is `Type.m`; `Outer.this.go()` is `Outer.this.go`; `this(..)`,
  `super(..)` and `yield(..)` are no calls. `Foo.class`, `Foo[]::new`, `Name<A>::new`
  and `X::<T>m` give type rows; `Foo::bar` and `Foo::new` give none.
- The fields of an anonymous class are no symbols and its methods are children of the
  enclosing method; methods in the body of an enum constant are children of the enum.
  A compact record constructor is no symbol. Record components give type rows; a
  record pattern (`instanceof R(A a)`, `case R(A a)`) gives rows for its parts and
  not for `R`. `case Type name ->` gives a type row.
- The second declarator of a field has no doc. `import` is read as a statement in a
  block and not in a class body. `module-info` declares nothing.

### C#

As `lang_csharp.rs`. Symbols: namespaces (`module`; a file-scoped one covers what is
left of its parent), classes and records (`class`, also `record struct`), structs,
interfaces, enums and their members (`const`), delegates (`type`), methods and
constructors, local functions (`function`), properties (`field`, the signature up to
the name), fields (one row per declarator, no doc). Indexers, operators, destructors
and events with accessors give no symbol. References: `using` targets
(`Target as Alias`); invocations (`F`, `a.b.F` for a receiver of at most three names,
else `.F`; `a?.F()` is no call); `new T(..)` as a call; type rows for names in a type
position (declared types, return types, casts, bases, type arguments, the element of
an array or of a nullable type), a qualified name as one row. There are no route rows
for C# in the reference. `cs_lex.rs` (strings: regular, verbatim, raw, interpolated
with the code in their holes as tokens inside the string's span, `$$"""` with `{{`,
`"x"u8`; preprocessor lines are not tokens, their offsets and kinds are kept beside)
and `cs_scan.rs`, built like the Java scanner.

The C# grammar of the reference is ambiguous in many places and resolves by its
tables, not by the language's rules. The readings below were found by probing
(`tsdump`, a scratch tool that prints the reference parser's tree) and on the
corpora, and are kept in `fixtures/Edge.cs`, `Shapes.cs`, `Probe.cs` and
`Directives.cs`:

- **Type positions.** A lone name after `is` or `as` is no row; `x as T?`, `x as T[]`
  and `x is List<T>` give rows for the element and the arguments. `where T : default`
  gives `type default`. `typeof(Ns.Gen<>)` is `type Ns.Gen<>`. `var` is none.
- **Casts.** `(T) x` is a cast before a name, a literal, `(`, `[`, `~`, `!`, `+`, `-`,
  `*`, `&`; so `(a) - b` and `(a)[0]` give `type a`. `(x)()` does not.
- **Declarations as arguments.** In an argument list, an index or a tuple, `Type name`
  declares: `F(a * b)` gives `type a` (a pointer), `F(a < b, c > d)` gives `type a`,
  `b`, `c`. `(a * b)` alone is a product.
- **Generics read as comparisons.** `f<A>(x)` is a call with type arguments, except:
  after a cast (`(int)c.Q<E>(x)`: no call, no type; and so for the rest of that
  chain, and for `(T)new H<E>(x)`, which keeps `call H`); when the one type argument
  is a tuple that could be a value (`Q<(string? x, string? y)>(a)`); when the sole
  argument is `new D<T> { .. }` and the value ends there; `G<A>(x)[0]` (comparisons,
  and a cast of `[0]` to `x`); `new D<A>(x) { .. }` (always with one type argument,
  and with several where a comma separates values: `call D`, `type x`);
  `foreach (A<B> x in ..)`. With several type arguments the comparison reading needs
  a place where commas separate values.
- **Patterns.** `Type(a, b)` is a pattern with a type row in an arm of a `switch`
  expression or inside another pattern; after `case` it is a call; after `is` a simple
  name gives nothing and a qualified one a call; with a dotted name or a call among
  its parts it is a call everywhere (`nameof(object.Equals)`). `(A.B, C.D)` in a
  pattern holds constants, no types.
- **Receivers.** `A.B<T>.C()` is `A.B<T>.C`; `Foo<T>.C()` is `.C`; `global::A.B.C()`
  and `&a.B()` are `.C` and `.B`; `x[..y.M()]` is `y.M`.
- **Preprocessor.** The grammar reads the code of every branch. `#if .. #endif`
  around the first attribute lists of a declaration is part of it (its span starts at
  `#if`). A preprocessor line between a comment and a declaration takes the comment
  (no doc). A file-scoped namespace inside `#if` ends with `#endif`; inside `#else`
  or `#elif` with the last token before `#endif`; a namespace in a later branch is a
  child of the one in the first.
- `using global::A;` gives no import and `using global::A.B;` gives `global::A.B`.
  A method directly in the braces of a namespace is a `method`; a function among the
  statements of a file is a `function` without doc. `class C { };` includes the `;`.
  `await (x)`, `__makeref(x)` and the words of a query are no calls;
  `from T x in xs` gives `type T`. `new (A, B)[n]` gives the types of the tuple.
  `[A] (x) => ..` is a lambda with an attribute. A value named `async` is an error to
  the grammar: the file is `partial` (376 of the 383 files of the second corpus that
  the reference marks so are such files).

### C

As `lang_c.rs` over the C grammar (`"c"`: `.c` and `.h`; C++ has a scanner of its own, below).
Symbols: function definitions and prototypes (`function`; a prototype's span is its
whole declaration), structs and unions with a name and a body (`struct`), enums
(`enum`) and enumerators (`const`, children of a named enum), fields (`field`),
typedef names (`type`), variables outside functions (`var`), `#define` (`macro`, the
signature up to the name or the parameters, the span with the line end and with the
comments on the line). References: `#include` paths as written (`<stdio.h>` with its
brackets); calls (`f`, `a.b` and `a->b` when the receiver is one name, else `.b`);
type rows for every name in a type position; calls in the condition of an `#if`
(`#if FOO(1)`); the URL of a client call and gRPC method names as elsewhere.

`c_lex.rs` makes one token of every preprocessor line, with its continuation lines
and the comments on it. `c_scan.rs` is a loop over the tokens with a stack of frames.
Where a statement may start, a look ahead decides whether a declaration stands there,
adds its symbols, and gives its tokens roles (a type to reference, a declared name,
the body of a function, the body of a struct); the loop then meets each token with
its role, and reads a token without one as part of an expression. Declarators and
parameter lists are read by functions that call each other, to a depth of 40.

C cannot be parsed without knowing which names are types. The reference grammar does
not know either and settles each case by fixed preferences, which are followed here.
They were found by probing and on the corpora; `fixtures/edge.c`, `exprs.c` and
`preproc.h` hold them with the reference's rows, and `tests/c.rs` 130 small cases.

- **Statement or declaration.** In a block `a * b;`, `a * b = c;`, `a * b, c;` and
  `a b;` declare (`type a`); `a * (b);`, `a(b);`, `T (y);` and `a (*b)(c);` are
  expressions (a call of `a`), unless the parameters can only be types
  (`T (*f)(const char *);`). After `if (..)`, `else`, `while (..)`, `for (..)` and
  `do` only a statement can stand (`if (q) T * w;` multiplies); after a label or a
  `case` a declaration can. At the top `X (b);` calls and `X;` is nothing.
- **Casts.** `(a)b`, `(a)1`, `(a)"s"`, `(a)~b`, `(a)!b`, `(a)++b`, `(a){..}` and
  `(a)sizeof b` cast (`type a`); `(a)*b`, `(a)-b`, `(a)&b`, `(a)(b)`, `(a)[1]` and
  `(a)++;` do not. `(a)(b)c` casts twice. A parenthesis that can only hold a type
  (`(a *)`, `(struct s)`, `(unsigned a)`) casts whatever follows.
  `sizeof(a)` gives nothing, `sizeof(a *)`, `sizeof(a){1}` and `sizeof(a)(b)` give
  `type a`. One reading comes from the grammar's lexer, which takes `-1` as one
  number where it can: `(T)(sizeof(a)-1)` gives `type T` and `type a`, while
  `(T)(sizeof(a) - 1)` and `(int)(sizeof(a)-1)` give nothing.
- **Parameters.** A lone name is a type (`f(a, b)` declares two parameters of types
  `a` and `b`) except in an old-style definition (`int f(a, b) int a; char *b; {`).
  `unsigned a` names a parameter, `unsigned a b` has type `a`. `void (cb)(int)` in a
  parameter list is a function type with a parameter of type `cb`.
- **What a declarator declares** is read from the outside in as the reference does:
  `int (*fp)(void)` is a variable, `int *(*get(void))[3]` a function `get`,
  `f(a)(b)` nothing. A typedef whose name is one of the grammar's primitive types
  (`typedef unsigned long size_t;`) gives no symbol; `typedef void (name)(int);`
  gives the symbol and a `type name` row as well; `(__cdecl *name)` loses the name.
- **Keywords as names.** Where no type can stand the grammar's lexer gives `int`,
  `void` and even `else` as plain names: `API int (name)(T *x);` declares a function
  `int`... of a function, so no symbol; `T (*get)(void);` in a block is a call with
  the argument `void`; `_Generic(x, default: 0)` gives `type default`; after
  `#if X` an `else y = 1;` declares `y` of type `else`, and `else if (c) { }`
  defines a function `if`.
- **Macros.** `NAME(type) declarator` is a type written with a macro (`type` row for
  the argument, none for `NAME`), also `NAME(x);` among the fields of a struct.
  `NAME(x) { .. }` at the top is a function definition of type `NAME` without a
  symbol. After the parameters of a definition names and calls may follow
  (`void f(void) NOEXCEPT MACRO(x) {`, with `call MACRO`); so
  `A(x) B(y) C(z) int main(void) { }` is one function `B`.
  `"text" NAME(x)` is no call (the name is part of a string to the grammar).
- **Preprocessor.** The code of every branch is read. A field directly inside
  `#if` in a struct is no symbol (its parent is not the struct's body); an
  enumerator there is. `#define NAME` followed by blanks and the line end takes the
  next line that is not blank as its value (the grammar's line end must follow at
  once), so that line gives no rows. `#import` and `#include_next` are no imports.
- **Docs.** The comment above a declaration goes to its first symbol
  (`typedef struct p {..} p_t;`: to `p_t`); above a struct alone to the struct;
  above an enum alone without a name it is lost; a preprocessor line between a
  comment and a declaration takes the comment (a `#define` shows it as its doc).

`partial` is set for unclosed literals and brackets, and for what the
grammar is known to reject: a branch of `#if` that opens or closes a bracket for
another, a preprocessor line inside a declaration or an expression, a name after a
parameter (`int flag UNUSED`), an argument that is a type (`va_arg(ap, char *)`) or
an operator, a call followed by a block or a statement (`FOREACH(x) { .. }`), a
macro before the type (`EXPORT int f(void);`), a statement without its `;` before
`}`. On the four corpora 1,631 of the 1,696 files the reference parsed with errors
are `partial` here, and no file it parsed cleanly is.

### C++

As `lang_c.rs` over the C++ grammar (`"cpp"`). `cpp_scan.rs` started as a copy of
`c_scan.rs` and shares only the lexer with it (`c_lex::lex_cpp` adds raw strings):
the two grammars recover differently, and each scanner follows its own. To what C
has it adds: `namespace` (`module`; `namespace a::b` is the one module `a.b`),
`class` (`class`), members declared in a class body (`method`, `field`), functions
defined outside their class under the virtual scope of the class (`A::B::f` is
`A.B.f`), constructors, destructors (`~A`), operators (`operator+`, conversions give
no symbol), `using a = ..` and `typedef` (`type`), templates (the signature and the
span start at `template`), deduction guides, enumerators of scoped enums, and
variables in conditions. References: as C, and `new T` as a call of `T`, a call of a
template without its arguments (`f<int>(x)` is `f`), `a::b(x)` as `a::b`, a `type`
row for every name the grammar reads as a type (base classes, template arguments
read as types, casts, `static_cast<T>`, `catch (T& e)`, concept names in a `requires`
clause, the type after `->`), and nothing for `[[attributes]]`.

C++ cannot be parsed without knowing which names are types and which are templates.
The grammar does not know either and decides by fixed preferences; the scanner
follows the ones that could be found by probing (about 410 probes, each compared
with the reference's rows):

- Statements. `a * b;` and `a & b;` and `a<b> c;` declare. `A b(args)` in a block is
  a function declaration when every argument can be a type; a literal first argument
  makes it a variable with an initialiser unless the declarator has `*` or `&`.
  `T (*name)(args)` with one type word is an expression unless the parameters can
  only be types. `if (T* p = g())` and a `for` initialiser declare; the variable of
  a range `for` gives no symbol. `int(a) & b` is a value.
- `<`. `a<b>(c)` calls a template, `a<b>::c` names a member of one, `a < b > c`
  compares when a name or a number follows the `>`; before an operator other than
  `=` the template reading wins (`a<b> + c`). `x = a.b<0>(c);` compares, but
  `a.b<0>()` and `s << a.b<0>(c) << t` call. As the first argument of a call
  `e < a * b<T>::c` is the template `e<a * b<T>` and its member `c`. `&&`, `||`,
  `?` and braces are allowed inside the arguments of a type (`A<B, c ? d : e> f;`,
  `: base<x<y>{} && z>`), not inside those of a value.
- Casts. `(T)x`, `(a::b)&x`; `(a::b)(c)` and `(a)(b)` call; `(int(a))` is a value.
  `static_cast` and its kin are calls by that name with a `type` row for the target.
- Classes. A declaration in a class body behind `template<..>` is a `function`, not a
  `method`. `X(const X&) = delete;` is a method. `friend` declarations start after
  the word. `class MACRO Name { members; }` gives no class: `MACRO` is its type and
  the members are read as statements. `class X final {` is a class. An `#include`
  in a class body gives no import.
- Functions. A function-try-block belongs to the symbol, the signature stops before
  `try`. `void f() {};` is one declaration with the `;`. `MACRO void f() {` is the
  function with a `type MACRO` row; `NAME(A, B)(T x) { .. }` at file level gives
  types and no symbol; `FOREACH(a, b) { .. }` in a block is a nested function when
  its arguments can be types. A constructor defined outside its class without a
  template prefix loses the `type` rows of a lone template argument of its first
  parameter (`A::A(B<C> d)` gives `B` only): the grammar tried `A(B < C > d)` first.
- Lambdas, `requires` clauses and expressions, `decltype(x)::name(`, `operator()(a)`
  in an expression (a call of `operator`), `p->~Q()` (a call of `p->~Q`),
  user-defined literals, `T::template f<int>()`, explicit instantiations (types only).

`partial` is set by the rules of C and no others: unclosed literals and brackets, an
`#if` without its `#endif`, a preprocessor line where a statement must come first
(after `else` or `if (x)`), a name after a parameter, a call followed by a block or
a statement where neither reading above applies, and macro shapes among
enumerators. It is set for far fewer files than the reference sets it: see
"Agreement" below.

### Ruby

As `lang_ruby.rs` over the Ruby grammar (`"ruby"`: `.rb`, `.rake`, `.gemspec` and the
file names the caller's detection adds). `rb_lex.rs` holds the stateless readers of
literals and names; `rb_scan.rs` is one pass over the bytes with a stack of frames
(brackets, argument lists, keyword constructs, interpolations): there is no token
array, because what a `/`, a `<<`, a `?` or a `{` is depends on what was read before.

Symbols. `module` and `class` (a name `A::B` gives the symbol `B` inside the scopes
`A`; the signature runs to the body, so `class K < Base` and, when the first thing
in the body is a comment, that comment too, as in the reference); `def` as `method`
when it is `def self.x`/`def obj.x` or the nearest scope is a class or module, else
`function` (a `def` inside a `def`, or at top level); `attr_accessor`, `attr_reader`
and `attr_writer` with symbol arguments inside a class give a `field` each; an
assignment to a constant outside any method gives a `const` over the whole
assignment (`A = 1`, `A ||= 1`, `A::B = 1` as `B`; not `A, B = 1, 2`). `class << self`
gives nothing and its methods belong to the class around it.

References. A superclass and the arguments of `include`, `extend` and `prepend`, when
constants, are `type`. `require` and `load` with a string give `import`;
`require_relative` gives the path with `./` before it unless it starts with a dot.
A word with an HTTP method's name and a first argument that is a string starting
with `/` gives `route`. Everything else that the grammar reads as a call gives
`call`, named `recv.name` when the receiver is a constant, a scoped constant, `self`
or a plain word, `.name` for any other receiver, `name` without one; a call that
`route::is_client_call` accepts with a string argument gives `client_url` as well,
and so does a string that looks like a gRPC method.

What the grammar reads as a call, as found by probes and implemented:

- A bare word is nothing. It is a call when `(` follows directly, when a `{` or `do`
  block follows, when arguments follow and the word stands where a command may
  (`foo x`), or when it ends in `?` or `!`.
- A command may stand at the start of a statement, after `=` and `op=` (also after
  `a, b =`), after `and`, `or`, `not`, `!`, in the conditions of `if`, `unless`,
  `while`, `until`, `elsif` and `case`, after a modifier, as an argument or array
  element, after `return`, `break`, `next` and `yield`, and as the first argument of
  a command (`foo x y` calls both). Not after a binary operator, `?` and `:`, `=>`,
  `key:`, a splat or `&`, a sign, `when`, `in`, in a hash, in a parameter default.
- Whether what follows a word starts its arguments is decided as the grammar's
  scanner does: a word, number, quote, `@`, `$`, `~`, `!`, `->`; `-x`, `*x`, `**x`
  with a blank before and none after; `&x` when no `&`, `.`, `=` or blank follows;
  `[` and `(` with a blank before; `/x` with a blank before and no blank or `=`
  after; a `%` literal and a `<<WORD` heredoc even without a blank (`list<<item`
  starts a heredoc); `:sym`, `::X` and `?c` with a blank before.
- `A::B` is a constant unless arguments or a block follow; `A::b` is the call `A.b`.
- A line break ends a statement only after a complete operand and when the next
  line (comment lines put the question off) does not start with `.x` or `&.`; never
  inside brackets, after an operator, or while a `?` waits for its `:`.
- `do` belongs to the loop when a `while`, `until` or `for` condition is open, else
  to the call before it.
- Heredocs (`<<A`, `<<-A`, `<<~A`, quoted and raw forms, several on a line), `%`
  literals with nesting brackets, regex against division, `?c`, symbols, `=begin`
  comments, `__END__`. Interpolations in every literal that has them are read as
  code, to any depth, with the statement's state kept across them.
- A comment run is the doc of the symbol that is the next statement at the same
  level. The first statement of a class, module, method or block body gets none
  (the grammar gives that comment to the header); neither does one after the
  condition of `if`/`when`/`rescue` and friends when a line break ended it; `private
  def x` and a symbol wrapped in a modifier lose theirs; the first field of an
  `attr_accessor` takes it.

`partial`: an `end` or closer too many, a construct never closed, a literal or
heredoc interpolation never closed, a binary operator where an operand should stand,
`:` that starts no symbol, `class` without a constant, `def` without a name, and
nesting beyond 10,000 frames (the scan stops there). Outside any construct the
words `end`, `then`, `else`, `elsif`, `when`, `ensure` and `rescue` are names, as to
the grammar's recovery.

## Design

- `out.rs` holds what every language shares: the scope stack, qualified names, caps,
  doc runs, row order and the resolution of `impl` parents. A language is a module with
  `fn scan(out: &mut Out)` and one arm in `extract`.
- Lexers are byte loops that keep comments apart from tokens and pair brackets with
  recovery (an opener without a closer ends at its enclosing closer or at the end).
- The Rust scanner is a stack of frames, one per open bracket, each with a small state
  (start of statement, in a condition, in a match arm, the callee being read). Nesting
  costs heap, not stack. Types and patterns are read by recursive functions with a
  depth counter (`MAX_DEPTH` 48); deeper is skipped by bracket pairing.
- The Go scanner is the same kind of frame stack over the shared token helpers of
  `brace.rs`; its lexer adds the statement ends Go puts at line ends. Types are read by
  recursive functions to depth 40.
- The JavaScript scanner is a frame stack too, with no recursion: scopes end at a
  token index kept on a stack (`ends`), since a symbol's extent is known when it
  starts. TypeScript and TSX are the same scanner with flags, as the reference reads
  all three with one file; the type reader beside it recurses to depth 64.
- The Python scanner is a stack of indentation widths over logical lines. Expressions
  are read flat, token by token. The one recursion is into f-string fields, four deep.
- Work is linear in the input plus a sort of the references. Measured (release, one
  core): 4 MiB of real Rust in 45 ms, 4 MiB of real Python in 30 ms, and no generated
  worst case found above 90 ms for 4 MiB.

## Agreement with the reference

Measured by running the reference binary (`target/release/exograph`) over a scratch
repository and comparing every `sym`, `ref` and `dep` row, all columns.

| Corpus | Files | Rows | Identical files |
|---|---|---|---|
| Rust: this repository's `src` and `tests`, and registry crates used while writing | 536 | 27,503 sym, 207,305 ref | 536 |
| Rust: other registry crates, first run (held out) | 6,760 | 254,770 sym, 1,351,310 ref | 6,658 |
| the same after fixing what that run showed | 6,760 | | 6,722 |
| Python: a third of the standard library, first run (held out) | 386 | 13,000 sym, 37,408 ref | 386 |
| Python: more of it and site-packages, first run (held out) | 1,424 | 49,339 sym, 195,862 ref | 1,421 |
| the same after fixing what that run showed | 1,424 | | 1,424 |
| the same after the follow-up of 2026-12-19 | 6,760 | | 6,742 |
| `Cargo.toml` of every registry crate | 2,627 | 23,415 dep | 2,627 |
| The seven new manifest formats: real manifests from site-packages, Maven, NuGet and gem projects, first run (held out) | 489 | 3,424 dep | 489 |
| 30 hostile manifests of those formats, first run | 30 | 97 dep | 30 |
| `api`: Flask, FastAPI, Express, spring-petclinic, Gin, axum, Sinatra, grpc-gateway, OpenAPI-Spec, first run (held out) | (whole trees) | 4,775 api, 7,832 ref, 962 dep | 2 rows differ (comments between `.route` arguments in axum) |
| the same after fixing what that run showed | | 4,775 api | all rows identical |
| `api`, second held-out set (this repository, seven local projects, devise, rack, puma, pip, MediatR, Polly), first run after the fix | | 141 api, 491 ref, 433 dep | all rows identical |
| `api`: 13 hand-written edge cases (handlers, comments, methods, OpenAPI YAML/JSON, proto) | 13 | 106 api, 78 ref | 13 |
| 20 broken `Cargo.toml` texts | 20 | 26 dep | 20 |
| exo_code's held-out corpus, Rust and Python files, before the follow-up | 1,576 | 52,936 sym, 226,530 ref | 1,559 |
| the same after it | 1,576 | | 1,567 |
| `package.json`: this machine's projects and `node_modules`, first run | 1,382 | 13,371 dep | 1,381 |
| the same after fixing the order of rows on one line | 1,382 | | 1,382 |
| 83 odd or broken `package.json` texts | 83 | 57 dep | 83 |
| `go.mod`: 26 from this machine, 433 from the Go module proxy, first run | 459 | 5,939 dep | 459 |
| 32 odd `go.mod` texts | 32 | 61 dep | 32 |
| Go: one local project used while writing | 917 | 17,049 sym, 84,505 ref | 917 |
| Go: five other local projects, first run (held out) | 5,558 | 112,236 sym, 561,307 ref | 5,553 |
| the same after fixing what that run showed | 5,558 | | 5,557 |
| Go: twelve public modules from the Go module proxy, first run (held out) | 2,927 | 54,433 sym, 273,869 ref | 2,924 |
| the same after fixing what that run showed | 2,927 | | 2,926 |
| Go: 600 files of those modules, each damaged once (cut, a bracket or line dropped, a quote added) | 600 | 9,545 sym, 48,171 ref | 379 |
| JavaScript: globally installed packages, used while writing | 2,000 | 27,249 sym, 123,958 ref | 2,000 |
| JavaScript: one project's `node_modules`, first run (held out) | 1,732 | 22,878 sym, 72,026 ref | 1,730 |
| the same after fixing what that run showed | 1,732 | | 1,732 |
| JavaScript: two other `node_modules` trees, first run (held out) | 6,000 | 52,366 sym, 205,979 ref | 5,982 |
| the same after fixing what that run showed | 6,000 | | 5,999 |
| JavaScript with JSX: the React 18.3.1 source archive, first run (held out) | 1,769 | 30,366 sym, 127,857 ref | 1,241 |
| the same after fixing what that run showed | 1,769 | | 1,258 |
| JavaScript: 600 files of those trees, each damaged once | 600 | 5,288 sym, 18,663 ref | 395 |
| TypeScript: two local projects and `.d.ts` of installed packages, used while writing | 2,099 | 38,886 sym, 145,962 ref | 2,093 |
| TypeScript: a third local project and other `.d.ts`, first run (held out) | 3,894 | 105,931 sym, 366,761 ref | 3,840 |
| the same after fixing what that run showed | 3,894 | | 3,869 |
| TypeScript: more of that project and another `node_modules`, first run (held out) | 4,334 | 86,863 sym, 340,061 ref | 4,274 |
| the same after fixing what that run showed | 4,334 | | 4,280 |
| TypeScript: 600 files of the last corpus, each damaged once | 600 | 12,070 sym, 45,613 ref | 349 |
| TSX: four local projects, used while writing | 515 | 5,076 sym, 28,116 ref | 513 |
| TSX: half of a fifth project, first run (held out) | 2,000 | 20,723 sym, 164,241 ref | 1,988 |
| TSX: the other half, first run (held out) | 1,978 | 20,211 sym, 170,420 ref | 1,960 |
| the same after fixing what that run showed | 1,978 | | 1,961 |
| TSX: 600 files of that half, each damaged once | 600 | 6,128 sym, 49,074 ref | 317 |
| Java: local projects, used while writing | 298 | 5,903 sym, 43,937 ref | 298 |
| Java: six public libraries (Maven Central source jars), first run (held out) | 2,813 | 54,855 sym, 252,775 ref | 2,804 |
| the same after fixing what that run showed | 2,813 | | 2,812 |
| Java: three other libraries, first run (held out) | 5,000 | 77,208 sym, 370,177 ref | 4,999 |
| the same after fixing what that run showed | 5,000 | | 5,000 |
| Java: 600 files of the last corpus, each damaged once | 600 | 7,767 sym, 38,087 ref | 319 |
| C#: four public libraries and local files, used while writing | 1,395 | 20,373 sym, 95,433 ref | 1,367 |
| C#: three other libraries, first run (held out) | 5,860 | 124,814 sym, 642,358 ref | 5,652 |
| the same after fixing what that run showed | 5,860 | | 5,697 |
| C#: four more, first run (held out) | 5,000 | 62,883 sym, 285,824 ref | 4,930 |
| the same after fixing what that run showed | 5,000 | | 4,965 |
| C#: 600 files of the last corpus, each damaged once | 600 | 6,248 sym, 27,117 ref | 262 |
| C: local projects, used while writing | 1,117 | 79,953 sym, 395,396 ref | 971 |
| C: redis, lua, zlib, jq (`.c` and `.h`), used while writing | 900 | 33,567 sym, 121,541 ref | 659 |
| C: curl, libuv, nginx, first run (held out) | 1,602 | 42,619 sym, 151,130 ref | 1,328 |
| the same after fixing what that run showed | 1,602 | | 1,360 |
| C: git, sqlite, tmux, first run (held out) | 1,472 | 63,152 sym, 255,287 ref | 1,189 |
| the same after fixing what that run showed | 1,472 | | 1,199 |
| C: 600 files of the last corpus, each damaged once | 600 | 24,484 sym, 95,600 ref | 312 |
| the same after the C++ work (`/*` never closed) | 600 | | 317 |
| C++: leveldb, fmt, nlohmann/json, spdlog, used while writing | 584 | 13,697 sym, 78,117 ref | 418 |
| C++: abseil, googletest, Catch2, first run (held out) | 942 | 26,644 sym, 172,789 ref | 468 |
| the same after fixing what that run showed | 942 | | 501 |
| C++: protobuf, rocksdb, grpc, first run (held out) | 1,800 | 47,923 sym, 482,681 ref | 1,463 |
| the same after fixing what that run showed | 1,800 | | 1,580 |
| C++: SFML, imgui, re2, yaml-cpp, bitcoin, folly, first run (held out) | 1,800 | 44,832 sym, 351,226 ref | 1,217 |
| the same after fixing what that run showed | 1,800 | | 1,276 |
| C++: qBittorrent, ninja, rapidjson, libzmq, taskflow, GSL, first run (held out) | 1,800 | 36,028 sym, 236,430 ref | 1,364 |
| the same after fixing what that run showed | 1,800 | | 1,399 |
| C++: 600 cleanly parsed files of the protobuf corpus, each damaged once | 600 | 10,933 sym, 122,099 ref | 365 |
| Ruby: Homebrew, the system Ruby's library and local projects, used while writing | 1,500 | 23,002 sym, 121,162 ref | 1,500 |
| Ruby: sinatra, jekyll, devise, rake, sidekiq, used while writing | 729 | 6,461 sym, 49,684 ref | 720 |
| Ruby: rails and puma, first run (held out) | 1,800 | 25,778 sym, 139,361 ref | 1,800 |
| Ruby: rubocop, fastlane, rspec-core, first run (held out) | 1,800 | 13,927 sym, 126,186 ref | 1,799 |
| Ruby: 600 files of the last corpus, each damaged once | 600 | 4,049 sym, 38,106 ref | 353 |

Of the 18 files of the larger Rust corpus that still differ, 16 are files tree-sitter
itself parsed with errors (`partial`); 2 of the 6,701 it parsed cleanly differ, by 7
rows in all. Of the 9 of exo_code's corpus, 4 are extraction: three files with
`#[expect(..)]` on a tuple element (6 `call expect` rows, see below) and one Python
file made to be broken; all four are `partial` on both sides. The other 5 are not
extraction but which contents the reference's indexer parses at all (a binary file,
an oversize one, a generated one, two paths with the same content), which the
comparison script here does not model. The 67 `Cargo.toml` of that corpus give the
same 461 `dep` rows. In it every content the reference marks `partial` is partial
here and no other.

Go, split by how tree-sitter parsed the file. Parsed cleanly: 9,389 of 9,391 files
of the three corpora are identical. The two that are not: one file of 3.4 MB that the
reference's indexer does not parse at all (not extraction), and one case of the grammar
(`if !pkg.Name { .. }` followed by a bare block, see below). Parsed with errors: all 10
such real files have identical rows; 7 of them are `partial` here too. Of the 600
damaged files, the 247 that still parse cleanly are all identical; of the 353 with
errors 132 are identical, and their rows agree to 93% (`sym`) and 90% (`ref`): the
difference is which function a stretch after the damage belongs to. 286 of the 353 are
`partial` here; no file is partial here that is whole there.

JavaScript, split the same way. Parsed cleanly: all 10,453 such files of the four
corpora are identical (415 more are files neither side reads: minified, or too long a
line). Parsed with errors: 633 real files, of which 122 are identical. 628 of them are
in the React archive, which is written with Flow type annotations that the JavaScript
grammar does not know; there the rows agree to 48% (`sym`) and 72% (`ref`), and only 8
are `partial` here, since the scanner reads past annotations without noticing. Of 370
damaged files with errors 165 are identical, rows agree to 75% (`sym`) and 79%
(`ref`), and 346 are `partial` here.

TypeScript. Parsed cleanly: all 10,054 such files of the three corpora are identical
(2,041, 3,822 and 4,191; the first held-out run had 3,793 of 3,822, the second 4,185
of 4,191). 114 more are read by neither side. Parsed with errors: 159 real files, 74
identical. Nearly all are syntax newer than the reference's grammar
(`import("m").T<A>`, instantiation expressions `f<T>` without a call, `out` and `in`
on type parameters, `accessor`), which this scanner reads without error: none of the
159 is `partial` here, and the rows differ where the grammar's recovery dropped or
invented something (in the last corpus the 80 such files share 4,136 of 5,445 `sym`
rows and 14,311 of 15,939 `ref` rows). Of the 600 damaged files the 193 that still
parse cleanly are identical; of the 401 with errors 150 are identical, rows agree to
70% (`sym`) and 84% (`ref`), and 346 are `partial` here.

TSX. Parsed cleanly: all 4,326 such files are identical (510, 1,926 and 1,890; the
first held-out run had all 1,926, the second 1,889 of 1,890, the one a comment kept
from inside a callback for the next class member). Parsed with errors: 156 real
files, 125 identical, none `partial` here; the cause is again newer syntax, mostly
`f<T>()` in a parenthesis, and in the first held-out half the rows of such files
agree to 99% (`sym`) and 100% (`ref`). Of the
600 damaged files the 176 that parse cleanly are identical; of the 423 with errors
140 are identical, rows agree to 79% (`sym`) and 85% (`ref`), and 336 are `partial`
here.

Java (Guava, commons-lang3, Spring web, webmvc and core, Jackson databind, JUnit
Jupiter, Netty HTTP codec, Kafka clients, a sample of Hibernate core). Parsed cleanly:
all 8,110 such files of the three corpora are identical (298, 2,812 and 5,000; the
first held-out run had 2,804 of 2,812, the second 4,999 of 5,000); one file is read by
neither side. No real file parsed with errors. Of the 600 damaged files the 229 that
still parse cleanly are identical; of the 371 with errors 90 are identical, rows
agree to 59% (`sym`) and 68% (`ref`), and 278 are `partial` here.

C# (Newtonsoft.Json, Dapper, Serilog, MediatR and local files; EF Core, AutoMapper,
Polly; a sample of ASP.NET Core, Jellyfin, NUnit, Humanizer). Parsed cleanly: 11,750
of 11,751 such files are identical (1,322 of 1,322; 5,472 of 5,473; 4,956 of 4,956;
the first held-out run had 5,427 of 5,473, the second 4,922 of 4,956); the one is
`(null, not null) =>`, see below. 7 files are read by neither side. Parsed with
errors: 497 real files (72, 383 and 42), far more than in the other languages,
because the grammar does not take a value named `async` (EF Core's tests) nor
`#if` in the middle of a declaration or an expression. 272 of them are identical;
376 of the 383 are `partial` here too, none of the 72 and 16 of the 42; where the
rows differ it is the grammar's recovery (in the second corpus they share 15,331 of
20,947 `sym` rows and 72,673 of 140,859 `ref` rows). No clean file is `partial` here.
Of the 600 damaged files 208 of the 209 that still parse cleanly are identical (the
one: a `/*` never closed, which the reference parser takes without error to the end
of the file, `partial` here); of the 391 with errors 54 are identical, rows agree to
51% (`sym`) and 48% (`ref`), and 301 are `partial` here. The agreement is lower than
for Java because the grammar, when a class header is damaged, tends to drop the class
and keep its members as children of the namespace.

C. Parsed cleanly: all 3,395 such files of the four corpora are identical (874, 455,
1,223 and 843; the first held-out run had 1,199 of 1,223, the second 837 of 843).
Parsed with errors: 1,696 real files, a third of all, because the grammar has no
preprocessor: a macro where a keyword or nothing should stand (`UNUSED` after a
parameter, `EXPORT` before a type, `FOREACH(x) {`) is an error to it. 794 of them are
identical. For the others the rows were compared without their local ids (one row
more or less shifts every id after it): of the reference's rows 97.3%, 96.0%, 94.4%
and 97.8% of the `sym` rows and 99.7%, 98.5%, 99.1% and 99.3% of the `ref` rows are
found here. What differs is the grammar's recovery: where it drops a function whose
header it could not read and takes the locals of its body as file-level variables,
or ends a declaration at a macro. The commonest recoveries are imitated
(`EXPORT type name(..)`, `void *CDECL name(..)`, `A B C d;`, `MACRO(a, b) { .. }`
with the body's declarations as variables, `int x __attribute__((..));`, `MACRO(A,
B)` among enumerators). Of the 600 damaged files 125 of the 126 that still parse
cleanly are identical (the other: one
`else` left without its `if`, which the grammar reads as a type); of the 474 with
errors 192 are identical, 91.7% of the `sym` rows and 99.0% of the `ref` rows are
found, and 450 are `partial` here.

C++. The files fall in two groups, and the result is different for each.

Parsed cleanly by the reference: 4,442 files of the five corpora, of which 4,410 are
identical in every row and in the flag (399 of 399, 461 of 469, 1,434 of 1,438, 1,120
of 1,132, 996 of 1,004). The first runs on the four held-out corpora, before anything
was fixed for them, had 428 of 469, 1,337 of 1,438, 1,071 of 1,132 and 971 of 1,004;
so a fifth corpus should be expected to start near 97% and not at the figures after
fixing. No cleanly parsed file is `partial` here now (first runs: 18, 1, 11 and 5).
The 32 that still differ, by a few `ref` rows each (a `sym` row in one
file), are listed under "Known differences"; 21 of them are one cause, the grammar's
choice among readings of nested template arguments, which is not a rule that could
be found.

Parsed with errors by the reference: 2,473 files, more than a third of all (abseil
and googletest: 473 of 942), mostly for macros where the grammar wants a keyword or
nothing (`ABSL_NAMESPACE_BEGIN`, `TEST(a, b) {`, an export macro in a class head)
and for `<` it reads the other way. Here agreement is partial and should be read as
such: 753 of them are identical in their rows (19, 40, 146, 149 and 399 per corpus),
1,720 are not. Compared without local ids, of the reference's rows in these files
there are found here 45.5%, 60.9%, 89.5%, 82.0% and 78.6% of the `sym` rows and
89.8%, 88.1%, 98.5%, 97.2% and 96.4% of the `ref` rows. The `sym` figures are low
where one error early in a file changes the reading of everything after it: with
`ABSL_NAMESPACE_BEGIN` or an unbalanced `extern "C" {` the grammar loses the
namespace or the class, and the reference then stores the members under other
qualified names, or as variables; here the namespace and the class stay. The common
recoveries are imitated (those listed under "C++" above); the rest is not. The
`partial` flag agrees less than for the other languages: of the 2,473 files 1,749
are `partial` here and 724 are not (the scanner reads through a macro where the
grammar reports an error). A caller that treats `partial` as "rows may be off"
should, for C++, expect rows that differ from the reference's without the flag.

Of the 600 damaged files 234 still parse cleanly; 232 of them are identical and 2
are `partial` here (one at an `#else` inside a block, one at a call followed by a
block; the rows of one of the two are equal all the same). Of the 366
with errors 132 are identical, 346 are `partial` here, and without local ids 79.2%
of the `sym` rows and 99.3% of the `ref` rows are found.

Ruby. Parsed cleanly: all 5,810 such files of the four corpora are identical (1,494,
720, 1,800 and 1,796), and both held-out corpora were so on their first run; before
that the first run on a corpus used while writing had 660 of 720 (doc comments
after a command call, since fixed). 4 files are read by neither side. Parsed with
errors: 15 real files, 9 of them ERB templates with a `.rb` name; 5 are identical
(14 are `partial` here),
the others differ where the grammar recovers (`:$'` and `:$:` as symbols,
`defined?:` as a hash key, `<%= %>` in a class name). No clean file is `partial`
here; after the held-out runs the `partial` rules for misplaced operators were
added, which changed no row of them. Of the 600 damaged files all 290 that still
parse cleanly are identical; of the 310 with errors 63 are identical, 296 are
`partial` here, and without local ids 50.5% of the reference's `sym` rows and 97.0%
of its `ref` rows are found. The `sym` figure is low for one reason: when the
grammar cannot close a class or module it drops the symbol and stores its methods
as top-level functions with other names (`run` for `Fastlane.Actions.X.run`); here
the class stays and ends where the file does.

## Known differences from the reference

1. **Error recovery is not tree-sitter's.** For source with syntax errors the
   reference's rows depend on how the grammar recovers; here the scanner goes on at the
   next token it understands. Rows for the broken stretch can differ either way.
2. **`partial` means less.** The reference stores `partial` for a tree with any error
   node. Here it is set for the errors listed under "What is extracted"; other
   valid-looking nonsense is not noticed. On the larger held-out Rust corpus the
   reference marks 51 files partial; 38 of them are partial here, and no file is
   partial here that is whole there. What is not flagged are single cases of the
   grammar: a macro in a `where` clause, `~const` in a macro, `dyn` first in generic
   arguments, an attribute inside a struct pattern, a few forms of `impl` and `match`
   it does not know. A parenthesised expression with an attribute and no comma is not
   flagged either.
3. **`api` rows** agree row for row on every corpus measured (see "Agreement"). The
   reference reads a comment between call arguments as an argument (tree-sitter keeps
   comments as named children): a comment before the path of `.route(`, before its
   second argument, or after the handler of a Go or JavaScript route changes the row
   there, and this is imitated by looking for a `/` byte between the tokens
   (`brace::comment_between`). OpenAPI JSON with repeated keys keeps the last value as
   `serde_json` does; a document nested deeper than the reader's limit gives no rows.
4. **Rust, two known cases in clean code**: `&'a()` inside a macro's tokens (the
   reference takes the lifetime's name as a call); `let Name::<_, 4>(x) = ..` (the type
   reference of a turbofish in a pattern is missing here). **And in code with errors**:
   an attribute on a later tuple element. The parse is `partial` on both sides, but in
   three corpus files the grammar's recovery reads `#[expect(clippy::unwrap_used)]` as
   an array holding a call and the reference stores `call expect` (6 rows in all).
   Small probes of the same shape did not give that row (the recovery depends on the
   surrounding code), so it is not imitated. Likewise `let x: Vec::<u8> = Vec::new();`
   (the reference takes `Vec::new` as a type) and a struct field of type `Vec::<u8>`
   (its symbol ends early); a Python `def name(:` whose parenthesis never closes (a
   symbol here, none in the reference).
5. **Python**: the reference stops reading an annotation after 256 nodes, here all of it
   is read (this now also holds for the value of a `type(x).a = value` statement);
   `1.5.hex()` is no call here; `type(x).a: T = v` and `type[..] = v` are not read as
   `type` statements here; a `*name` that the
   grammar reads as a pattern is handled for the forms probed (`[*x.f()]`, `{*x.f()}`,
   and after `=`, `in`, `return`, `yield`) and may differ in others.
6. **Cargo.toml**: rows on one line come in key order, not necessarily the reference's;
   the TOML reader's recovery was matched to the reference on the 20 broken texts in
   the tests, not derived from the `toml` crate, so other broken manifests may differ.
   Dates and numbers are not validated (no row depends on them).
7. **package.json**: whether a number is too large for the reference's library is
   decided by `str::parse::<f64>` giving infinity; the library multiplies in floating
   point and may differ in the last digit of the limit (1.7976931348623157e308 passes
   and 1.7976931348623159e308 fails in both).
8. **Go**: `if !cfg.Flag { f() }` directly followed by a bare block `{ .. }`: the
   grammar sometimes reads `cfg.Flag{ f() }` as a composite literal and the next block
   as the body, and the reference stores `type cfg.Flag` (one file in 9,400; whether it
   does depends on what follows, so it is not imitated). `a.b[c.d][e.f](x)`: the
   reference takes `e.f` as a type argument, here it is an index. In damaged files the
   recovery differs as for the other languages; `partial` is not set for errors that
   are neither a literal nor a bracket (a stray keyword, `goto` without a label).
9. **JavaScript**: code the grammar does not parse (Flow annotations, damage) gives
   different rows and is mostly not flagged `partial`; an upper-case JSX name is
   tested for ASCII letters only (`<Ünit />` is a call in the reference, not here);
   `router.get("/x", h)` on a receiver that is not a chain of names
   (`express().get(..)`) is no route here.
10. **TypeScript and TSX**: syntax the reference's grammar does not know is read
   here without `partial` and with the rows a newer grammar would give. Types nested
   deeper than 64 give no rows for the part beyond. The rule for `x as A.B.C` is
   fitted to probes and three corpora, not derived from the grammar. A function
   declaration followed on the next line by a binary operator
   (`function f() {}` then a line starting with `>`) is one expression to the grammar
   and gives no symbol there; here it is a declaration. In TSX,
   `<T>(text): more</T>` is told from a call signature `<T>(x: T): T` by looking for
   `</T>` within 4,000 bytes.
11. **Java**: nothing known in clean code. `partial` is set for unclosed literals,
   comments and brackets only.
12. **C#**: `(null, not null) =>` in a `switch` expression: the reference grammar
   reads the second part as a declaration of type `not` (one `type not` row, one
   file in 11,751); not imitated. `new A<B>(new D<T, U> { .. })` and the other
   generics-as-comparisons readings above are fitted to probes and three corpora,
   not derived from the grammar's tables: other shapes may fall the other way. A
   `#if` that cuts a declaration or an expression in two is an error to the grammar
   and is read here as if the lines of every branch stood one after another, without
   `partial` unless the brackets no longer pair. An unterminated `/*` is `partial`
   here and not there.
13. **C**: nothing known in files the reference parses cleanly, but the readings
   listed under "What is extracted" are fitted to probes and four corpora, not
   derived from the grammar's tables; in particular the choice between a cast and a
   call for `(a)(b)` inside larger expressions follows the cases seen. `else`
   without an `if` before it is read as a type only directly after a preprocessor
   line. The reference gives up on a declarator after 12 levels (`int ************x`);
   here the limit is 40 levels of parentheses. In files with errors the rows follow the recoveries listed
   above and differ elsewhere.
14. **Ruby**: nothing known in files the reference parses cleanly. The call rules are
   fitted to 500 probes and four corpora, not derived from the grammar's tables. Known
   on odd input: a stray `then` after a word at top level (`foo then`) is an argument
   to the grammar and nothing here. The grammar flags as errors, and this crate reads
   without `partial`: a command call where only an argument may stand (`{a: foo bar}`,
   `a ? foo bar : c`, `a && foo bar`, `foo a: bar baz`, `x = y rescue z 1`,
   `foo ?a : b`), `class Foo::bar`, and symbols the scanner refuses (`:$'`); the rows
   for those lines can differ. A symbol holding a character whose code ends in a
   blank's byte (`:☠`) is refused as the reference's scanner refuses it. Nesting is cut
   at 10,000 open constructs, the reference's parser has no such limit. In files with
   errors a class that lost its `end` keeps its members (the reference drops the class).
15. **C++**: in files the reference parses cleanly, 32 of 4,442 differ, all in `ref`
   rows unless said:
   - Nested template arguments (21 files: `std::unique_ptr<a<b>, c<d>>`,
     `x<y<z>, 1>::type`, arguments over several lines). The grammar is ambiguous
     between a type and a value for each argument, its parser keeps a bounded number
     of readings alive, and which names end up as `type` rows depends on what else
     stands in the statement. Here every argument that can be a type is one, so a
     `type` row is added or missing for a head or an argument.
   - A name in parentheses before `(` or `&`: cast or call is decided by the shapes
     seen, and three files have another (`m * (std::max)(a, b)`,
     `x = (std::min)(f(a), g(b))`, `(n::T)&(v[1]) == (n::T)&(v[2]) + sizeof(M)`).
   - `a < expr && b<T>::c` in an argument or a `for` condition, where the grammar
     reads a template of `a` (3 files; the rule here covers the first argument of a
     call only).
   - `.template operator()<..>(..)` and `.template operator[]<..>` (2 files): no
     call row here.
   - `sizeof(buf)-128*1024` after a cast: the grammar reads `buf` as a type (1 file).
   - `catch` cut from its `try` by an `#ifdef`: the reference makes a function named
     `catch`; not imitated (1 file, a `sym` row).
   - `is_x_v<a, b() && noexcept>` (1 file).
   Seen in probes only: a user-defined literal on a number followed by a call
   (`12_km.c()`). The readings are fitted to probes and corpora, not derived from
   the grammar's tables, and 51 of the 411 probes do not give the reference's row
   counts: nearly all are sources the reference parses with errors, some are the
   template ambiguity above. In files with errors the rows and the flag differ as measured
   under "Agreement".
16. **API shape**: one `Result` with an error instead of the reference's `Extracted`
   with `lang` and `parse` columns; kinds are enums; language detection is not here.
17. **Manifests read by hand-written readers** (`pom.xml` and `*.csproj` without
   `quick-xml`, `setup.cfg` without an INI library): matched to the reference's tests,
   to 489 real manifests and to 30 hostile ones, not derived from the libraries, so
   other broken XML may differ.

## Not done

- Language detection by path and shebang (`detect.rs`).
- Contracts, specs and proofs. Not compiled by Rattle yet.

## Sizes against the estimates

Code lines without tests: Rust 2,950, Python 1,290, Go 1,660, JavaScript 2,630,
TypeScript with TSX 1,400 more, Java 1,790, C# 2,990, C 2,310, C++ 3,900 and Ruby
2,780; the token helpers the brace languages share (`brace.rs`) are 320.

The estimate for TypeScript and TSX was 1,600 lines and they took
1,400; Java was put at 1,700 and took 1,790; C# at 1,800 and took 2,990, the excess
being the grammar's readings of `<` and of the preprocessor; C at 1,800 and took
2,260; Ruby at 1,800 and took 2,780, the excess being the rules for where a command
call may stand and what starts its arguments. C++ was put at 2,200 lines on top of C
and took 3,900 that share nothing with C but the lexer: nearly all of the excess is
the choice between a declaration and an expression and between a template and a
comparison, which the grammar makes by trying both.

## std APIs

Rattle's library (`library/{core,alloc,std}/src`) was searched for each API used. Not
found, and so not used in the crate's code (tests use std freely):

- `char::is_whitespace`, `char::is_control`, `char::len_utf8`, `char::to_digit`,
  `char::from_u32`: `text::ws_len` and `text::char_len` work on bytes;
  `manifest::push_code` encodes a code point and lets `from_utf8` judge it.
- `str::chars`, `char_indices`, `split_whitespace`, `trim`, `lines`, `split`,
  `trim_matches`: `text::trim`, `text::push_compact`, and the byte loops of
  `gomod.rs`.
- `HashMap`: `npm.rs` finds a key's line in a sorted list of the key uses
  (`sort_unstable_by`, `partition_point`).
- `slice::to_vec`, `Vec::extend_from_slice`: `text::push_bytes`, `text::string_of`.
- `Ordering::then`: `out::then`.
- `RangeInclusive::contains`, `Option::is_none_or`, iterator adaptors in general.
- Let-chains (`if let .. && ..`) and `?` are not used; `let .. else` is, as in the
  sibling crates, and `ts_scan.rs` keeps what its tries found in a table of its own.
  Eleven match guards remain (`Some(x) if cond =>` in `out.rs`,
  `py_scan.rs`, `py_stmt.rs`, `rust_scan.rs`, `rust_type.rs`); each can become a nested
  `if` when a proof wants it.

`cpp_scan.rs` fills its table with a loop of `push`, although `Vec::resize` exists
(`library/alloc/src/vec/editing.rt:290`; it was listed here as not found until
2026-12-19). `str::replace` (for `a::b` to `a.b`) and `Vec::swap_remove`
were found.

Used and found: `core::str::from_utf8`, `String::push_str`/`as_str`/`as_bytes`,
`Vec::push`/`pop`/`insert`/`last`/`last_mut`/`get`/`get_mut`/`with_capacity`/`clone`,
`String::pop`/`clear`,
`slice::sort_unstable`/`sort_unstable_by`/`starts_with`/`ends_with`/`first`,
`Option::take`/`is_some`/`is_none`, `u8::is_ascii_*`, `saturating_add`/`_sub`/`_mul`,
`u64::wrapping_mul` (the table's hash), `Ord::cmp` on integers, `str` and byte slices, `slice::partition_point`, and in `npm.rs` only: `str::parse::<f64>` and
`f64::is_infinite` (exo_json uses the same `parse`; `is_infinite` is in
`library/core/src/num/floats.rt:27`).

To check when first built with Rattle: `match` and `matches!` on byte-string patterns
(`b"fn" | b"mod"`), `derive(PartialOrd, Ord)` on `RefKind`, `for x in &vec`, one closure
that captures a shared reference (the sort in `out::resolve_virtual_parents`; two more
in `npm.rs`, a sort and a `partition_point`), and `include_str!` in the tests.

## Properties worth proving first

1. **Small pure functions with exact specs**: `nests_too_deep`, `has_very_long_lines`,
   `text::count_le` (binary search), `text::char_len`, `text::signature_of` (no
   newline, at most 400 bytes and `…`, cut on a character boundary),
   `route::http_method`, `route::normalize_route`, `route::is_grpc_method`,
   `manifest_kind`.
2. **The lexers are total and their tokens well formed**: every token span is
   non-empty (but Python's line ends), in bounds, on character boundaries, and spans
   ascend without overlap; each loop consumes at least one byte; `mate` pairs each
   bracket with at most one other, and pairs nest.
3. **No panic in `extract` and `manifest`**: every index is in bounds and no arithmetic
   overflows, given `source.len() <= MAX_PARSE_BYTES` (so offsets fit `u32`).
4. **Termination and bounded stack**: `Rs::run` moves forward each step (it enforces
   `next > i`); `type_at`, `pattern` and their helpers carry `depth <= MAX_DEPTH`;
   the TypeScript type reader carries `depth <= MAX_TYPE_DEPTH` and each of its loops
   moves forward or sets `bad` and steps one token;
   f-string fields `fstring_depth <= 4`; `Toml::run` moves forward each turn; the JSON
   reader's stack is at most 127 deep and each turn of its loop consumes a byte or
   returns.
5. **Output invariants** (the tests' `check_invariants`): for every symbol
   `start_byte < end_byte <= len`, lines agree with bytes, `local_id` is its index,
   `parent` is another row, `qname == parent.qname + "." + name`, name, qname and
   signature within their caps, symbols ascending by `start_byte`; for every reference
   the same span facts, `enclosing` a row, references ascending by
   `(start, end, kind, name)` without duplicates; at most `max_syms` and `max_refs`
   rows.
6. **Determinism**: `extract` and `manifest` are functions of their arguments.
7. **`dep` rows**: ascending by line, at most 20,000, fields within 200 bytes.
8. **The JSON reader accepts exactly RFC 8259 texts** (with the depth and number
   limits above): a small, closed specification, and the part of this crate whose
   spec is easiest to state.

## Where to split

The crate is 26,760 code lines without tests, far past the thousand a crate should
have. Clean cuts, each depending only on the ones above it:

| Crate | Files | Code lines |
|---|---|---|
| `exo_syntax_core` | `model.rs`, `text.rs`, `route.rs`, `out.rs` | 1,048 |
| `exo_syntax_rust_lex` | `rust_lex.rs` | 328 |
| `exo_syntax_rust` | `rust_scan.rs`, `rust_item.rs`, `rust_type.rs` | 2,631 |
| `exo_syntax_python` | `py_lex.rs`, `py_scan.rs`, `py_stmt.rs` | 1,288 |
| `exo_syntax_brace` | `brace.rs`: tokens, bracket pairing and comment lookup for the brace languages | 319 |
| `exo_syntax_go` | `go_lex.rs`, `go_scan.rs` | 1,657 |
| `exo_syntax_js` | `js_lex.rs`, `js_scan.rs`, `ts_scan.rs`: JavaScript, TypeScript and TSX | 4,031 |
| `exo_syntax_java` | `java_lex.rs`, `java_scan.rs` | 1,790 |
| `exo_syntax_csharp` | `cs_lex.rs`, `cs_scan.rs` | 2,991 |
| `exo_syntax_c` | `c_lex.rs`, `c_scan.rs` | 2,311 |
| `exo_syntax_cpp` | `cpp_scan.rs` (uses `c_lex.rs` of the crate above) | 3,896 |
| `exo_syntax_ruby` | `rb_lex.rs`, `rb_scan.rs` | 2,780 |
| `exo_manifest` | `manifest.rs` (its TOML reader, about 500 lines, could be `exo_toml`), `npm.rs` (its JSON reader, about 330 lines), `gomod.rs` | 1,489 |
| `exo_syntax` | `lib.rs`: the two entry points | 179 |

The Rust scanner is one `impl` over three files and is the hard one to cut: types and
patterns (`rust_type.rs`, 624 lines) need only the token helpers and `Out`, and could
be a crate of their own if the helpers move to the lexer crate; items and expressions
call each other (a `fn` in a block, a block in a `fn`).

JavaScript and TypeScript are one `impl Js` over two files. They cut the same way if
wanted: `js_lex.rs` (542) alone; the type reader of `ts_scan.rs` needs the tokens,
`Out` and four fields of `Js` (`quiet`, `bad`, `depth`, `memo`), and could take them
as a struct of its own; the TypeScript declarations (`interface`, `enum`,
`namespace`, about 500 lines) call back into the statement loop and stay with it.
Java and C# use `brace.rs` as Go and JavaScript do: a lexer that fills its `Toks`,
and a frame-stack scanner over it; each is one `impl` in one file, and cuts, if
wanted, between the type reader (`ty`, `core`, `type_args`, `parameters`: about 500
lines in C#) and the rest. C does the same. C++ is one `impl` of 3,900 lines; it
cuts between names and types (`path`, `targs_end`, `spec`, `declarator`, `params`:
about 1,500 lines that need only the tokens and the role table) and the statement
loop with its declarations and expressions. Ruby does not use
`brace.rs`: `rb_lex.rs` (stateless readers) and `rb_scan.rs` (one `impl`, no token
array) need only `Out`, `text.rs` and `route.rs`.

## Tests

`src/tests/`: the reference's cases for all eleven languages (fixture rows, signatures,
docs, odd input, caps, deep nesting on a 256 KiB stack, long lines, gRPC names), 41
fixtures compared row for row with what the reference stored for them
(`fixtures/*.syms.txt`, `*.refs.txt`; `partial.rs` is the one the reference reads with
errors), invariants over this crate's own sources, every prefix of the fixtures, 6,000
damaged fixtures, about 170 hostile snippets, every byte value at the boundary, and
the manifest cases. `tests/followup.rs` holds the regression tests of the follow-up:
one per reading of the grammar listed above, the `partial` rules with cases on both
sides, and for `go.mod` and `package.json` the reference's rows for 31 and 76 odd
texts, the limits, a manifest of 60,000 dependencies, and 6,000 damaged manifests. `go.rs`,
`js.rs`, `ts.rs`, `tsx.rs`, `java.rs`, `cs.rs`, `c.rs`, `cpp.rs` and `rb.rs` hold, per language, the reference's own test, the
readings of the grammar with the reference's rows as the expectation, sources with
syntax errors, nesting and lists made to be deep or long (types 1,000 deep, 3,000
unclosed openers of each kind, a union of 20,000 members), and about 250 cut-off
snippets.

One-off runs (release, overflow checks on) found no panic and no broken invariant:
first 700,000 damaged sources and 200,000 damaged `Cargo.toml`; after the follow-up
550,000 damaged sources and 400,000 damaged `go.mod` and `package.json`. The second
run did find one fault, older than the follow-up and brought out by a new fixture: a
closer where the name of a constant generic parameter should stand
(`struct S<const} N ..`) was stepped over, so a declaration could reach past the block
it stood in. Fixed, with a test.

For C++: `fixtures/sample.cpp` is the reference's fixture; `edge.cpp`, `exprs.cpp` and
`modern.hpp` are 351 of the probes, joined, with the rows the reference stored for
the joined files; `cpp.rs` has 360 readings with the reference's flag and row counts
(13 of them sources it parses with errors; the 51 probes that disagree are not among
the tests), 16 sources with errors, 79 openers
nested 3,000 deep, nested template arguments, 4,000 comparisons in one expression,
and 420 cut-off snippets. The first run of these tests found a subtraction
below zero (`::a` at the start of a file), fixed. A one-off run after it (release,
overflow checks on) of 546,000 damaged C++ sources from the five corpora, the probes
and the fixtures, and 10,000 damaged C sources for the changed lexer, found no panic.
