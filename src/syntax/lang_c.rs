//! C and C++: one set of rules over two grammars.
//!
//! A prototype is a `function` symbol like a definition, since a header's prototypes are
//! what other files call. A struct, union, class or enum is a symbol where it has a
//! body, and a type reference where it does not. A method defined outside its class
//! (`int Client::price() {...}`) is `Client.price`. `#define` is a `macro`. Include
//! references are the path as written: `fast.h` for `"fast.h"`, `<stdio.h>` with its
//! brackets for a system header.

use tree_sitter::Node;

use super::iface::is_client_call;
use super::walk::{Flow, Rules, ScopeKind, Walker, compact, string_literal};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["comment"],
    transparent: &[],
    wrappers: &["template_declaration", "type_definition", "declaration"],
};

fn field_text<'a>(w: &Walker<'a, '_>, node: Node<'_>, field: &str) -> &'a str {
    node.child_by_field_name(field)
        .map(|n| w.text(n))
        .unwrap_or("")
}

fn children_by_field<'t>(node: Node<'t>, field: &str) -> Vec<Node<'t>> {
    let mut cursor = node.walk();
    node.children_by_field_name(field, &mut cursor)
        .filter(|n| n.is_named())
        .collect()
}

/// What a declarator declares.
enum Declared {
    /// A function: the scopes before its name (`A::B::f` gives `A`, `B`) and its name.
    Function(Vec<String>, String),
    /// A variable, field or typedef name.
    Name(String),
}

/// Peels pointers, references, arrays and initialisers off a declarator.
fn declared(w: &Walker<'_, '_>, declarator: Node<'_>) -> Option<Declared> {
    let mut cur = declarator;
    for _ in 0..12 {
        match cur.kind() {
            "identifier" | "field_identifier" | "type_identifier" => {
                return Some(Declared::Name(w.text(cur).to_string()));
            }
            "function_declarator" => {
                let inner = cur.child_by_field_name("declarator")?;
                return match inner.kind() {
                    // `int (*callback)(int)` declares a variable, not a function.
                    "parenthesized_declarator" => {
                        cur = inner;
                        continue;
                    }
                    _ => {
                        let (scopes, name) = function_name(w, inner)?;
                        Some(Declared::Function(scopes, name))
                    }
                };
            }
            _ => {
                cur = cur
                    .child_by_field_name("declarator")
                    .or_else(|| cur.named_child(0))?;
            }
        }
    }
    None
}

/// The scopes and the name of a function declarator's name node.
fn function_name(w: &Walker<'_, '_>, node: Node<'_>) -> Option<(Vec<String>, String)> {
    let mut scopes = Vec::new();
    let mut cur = node;
    for _ in 0..8 {
        match cur.kind() {
            "identifier" | "field_identifier" | "type_identifier" => {
                return Some((scopes, w.text(cur).to_string()));
            }
            "destructor_name" | "operator_name" | "operator_cast" => {
                return Some((scopes, compact(w.text(cur))));
            }
            "template_function" | "template_method" => cur = cur.child_by_field_name("name")?,
            "qualified_identifier" => {
                if let Some(scope) = cur.child_by_field_name("scope") {
                    let text = match scope.kind() {
                        "template_type" => field_text(w, scope, "name"),
                        _ => w.text(scope),
                    };
                    scopes.push(text.to_string());
                }
                cur = cur.child_by_field_name("name")?;
            }
            _ => return None,
        }
    }
    None
}

/// A path as written without template arguments: `std::make_unique<Pod>` is
/// `std::make_unique`.
fn path_text(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let mut parts: Vec<&str> = Vec::new();
    let mut cur = node;
    for _ in 0..12 {
        match cur.kind() {
            "identifier" | "field_identifier" | "type_identifier" | "namespace_identifier" => {
                parts.push(w.text(cur));
                return Some(parts.join("::"));
            }
            "template_function" | "template_type" | "template_method" => {
                cur = cur.child_by_field_name("name")?;
            }
            "qualified_identifier" => {
                if let Some(scope) = cur.child_by_field_name("scope") {
                    parts.push(match scope.kind() {
                        "template_type" => field_text(w, scope, "name"),
                        _ => w.text(scope),
                    });
                }
                cur = cur.child_by_field_name("name")?;
            }
            _ => return None,
        }
    }
    None
}

/// The span of a declaration: with its `template <...>` line when it has one.
fn decl_span<'t>(w: &Walker<'_, 't>, node: Node<'t>) -> Node<'t> {
    match w.parent() {
        Some(parent) if parent.kind() == "template_declaration" => parent,
        _ => node,
    }
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, field: Option<&'t str>) -> Flow {
    match node.kind() {
        "function_definition" => {
            let Some(Declared::Function(scopes, name)) = node
                .child_by_field_name("declarator")
                .and_then(|d| declared(w, d))
            else {
                return Flow::Descend;
            };
            let kind = if w.in_type() || !scopes.is_empty() {
                "method"
            } else {
                "function"
            };
            for scope in &scopes {
                w.push_virtual_scope(ScopeKind::Type, scope);
            }
            let span = decl_span(w, node);
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, kind, &name, body, Some(ScopeKind::Func));
        }
        "declaration" | "field_declaration" => {
            let in_class = w.in_type() && w.parent_kind() == "field_declaration_list";
            for declarator in children_by_field(node, "declarator") {
                match declared(w, declarator) {
                    // Inside a function body this is a variable built with arguments.
                    Some(Declared::Function(scopes, name)) if !w.in_func() && scopes.is_empty() => {
                        let kind = if in_class { "method" } else { "function" };
                        let span = decl_span(w, node);
                        w.add_sym(span, span, kind, &name, None, None);
                    }
                    Some(Declared::Name(name)) if in_class => {
                        w.add_sym(node, node, "field", &name, None, None);
                    }
                    Some(Declared::Name(name)) if !w.in_func() && !w.in_type() => {
                        w.add_sym(node, node, "var", &name, None, None);
                    }
                    _ => {}
                }
            }
        }
        "type_definition" => {
            for declarator in children_by_field(node, "declarator") {
                if let Some(Declared::Name(name) | Declared::Function(_, name)) =
                    declared(w, declarator)
                {
                    w.add_sym(node, node, "type", &name, None, None);
                }
            }
        }
        "alias_declaration" => {
            let name = field_text(w, node, "name");
            let span = decl_span(w, node);
            w.add_sym(span, span, "type", name, None, None);
        }
        "struct_specifier" | "union_specifier" | "class_specifier" | "enum_specifier" => {
            if let Some(body) = node.child_by_field_name("body") {
                let kind = match node.kind() {
                    "class_specifier" => "class",
                    "enum_specifier" => "enum",
                    _ => "struct",
                };
                let name = node
                    .child_by_field_name("name")
                    .and_then(|n| path_text(w, n));
                if let Some(name) = name {
                    let last = name.rsplit("::").next().unwrap_or(&name).to_string();
                    let span = decl_span(w, node);
                    w.add_sym(span, span, kind, &last, Some(body), Some(ScopeKind::Type));
                }
            }
        }
        "enumerator" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "namespace_definition" => {
            let name = compact(field_text(w, node, "name")).replace("::", ".");
            let body = node.child_by_field_name("body");
            if !name.is_empty() {
                w.add_sym(node, node, "module", &name, body, Some(ScopeKind::Module));
            }
        }
        "preproc_def" | "preproc_function_def" => {
            let name = field_text(w, node, "name");
            let end = node
                .child_by_field_name("parameters")
                .or_else(|| node.child_by_field_name("name"))
                .map(|n| n.end_byte())
                .unwrap_or_else(|| node.end_byte());
            w.add_sym_at(node, node.start_byte(), end, "macro", name, None);
            return Flow::Skip;
        }
        "preproc_include" => {
            if let Some(path) = node.child_by_field_name("path") {
                let name = match path.kind() {
                    "system_lib_string" => Some(w.text(path).to_string()),
                    _ => string_literal(w, path),
                };
                if let Some(name) = name {
                    w.add_ref("import", &name, path);
                }
            }
            return Flow::Skip;
        }
        "call_expression" => {
            let Some(function) = node.child_by_field_name("function") else {
                return Flow::Descend;
            };
            let (name, at) = match function.kind() {
                "field_expression" => {
                    let Some(member) = function.child_by_field_name("field") else {
                        return Flow::Descend;
                    };
                    let member_name =
                        path_text(w, member).unwrap_or_else(|| w.text(member).to_string());
                    match function.child_by_field_name("argument") {
                        Some(argument) if matches!(argument.kind(), "identifier" | "this") => {
                            let whole = w.text(function);
                            let arrow = whole.contains("->");
                            let joined = format!(
                                "{}{}{member_name}",
                                w.text(argument),
                                if arrow { "->" } else { "." }
                            );
                            (joined, function)
                        }
                        // A method of whatever the expression gives: `.name`.
                        _ => (format!(".{member_name}"), member),
                    }
                }
                _ => match path_text(w, function) {
                    Some(name) => (name, function),
                    None => return Flow::Descend,
                },
            };
            w.add_ref("call", &name, at);
            if let Some(first) = node
                .child_by_field_name("arguments")
                .and_then(|a| a.named_child(0))
                && let Some(literal) = string_literal(w, first)
                && is_client_call(&name, &literal)
            {
                w.add_ref("client_url", &literal, first);
            }
        }
        "new_expression" => {
            if let Some(ty) = node.child_by_field_name("type")
                && let Some(name) = path_text(w, ty)
            {
                w.add_ref("call", &name, ty);
            }
        }
        "type_identifier" => {
            let parent = w.parent_kind();
            let defines = match (field, parent) {
                (
                    Some("name"),
                    "struct_specifier" | "union_specifier" | "class_specifier" | "enum_specifier",
                ) => w
                    .parent()
                    .is_some_and(|p| p.child_by_field_name("body").is_some()),
                // A type name in a declarator is being declared: `typedef int (*visitor)(int)`.
                (Some("declarator"), _) => true,
                (Some("name"), "alias_declaration") => true,
                (_, "type_parameter_declaration" | "optional_type_parameter_declaration") => true,
                // `new Client(1)` is a call of the constructor, recorded as one.
                (_, "new_expression") => true,
                _ => false,
            };
            if !defines {
                w.add_ref("type", w.text(node), node);
            }
        }
        _ => {}
    }
    Flow::Descend
}
