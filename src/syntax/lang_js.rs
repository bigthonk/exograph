//! JavaScript, TypeScript and TSX: one set of rules over three grammars.
//!
//! Import references name the module and, after `#`, what is taken from it:
//! `./quote#quote`, `./quote#other as alias`, `./quote#default as def`,
//! `../lib/ns#* as ns`, and the bare specifier for a side-effect import or a `require`
//! that is not bound to a name. An exported or declared symbol's span starts at the
//! `export` or `declare` keyword. Overload signatures are symbols of their own.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call, is_router_name};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["comment"],
    transparent: &["decorator"],
    wrappers: &[
        "export_statement",
        "ambient_declaration",
        "lexical_declaration",
        "variable_declaration",
        "expression_statement",
    ],
};

fn field_text<'a>(w: &Walker<'a, '_>, node: Node<'_>, field: &str) -> &'a str {
    node.child_by_field_name(field)
        .map(|n| w.text(n))
        .unwrap_or("")
}

fn is_function_value(kind: &str) -> bool {
    matches!(
        kind,
        "arrow_function" | "function_expression" | "function" | "generator_function"
    )
}

/// The span of a declaration: with its `export` or `declare` keyword, and for a single
/// `const x = ...` with the `const`.
fn decl_span<'t>(w: &Walker<'_, 't>, node: Node<'t>) -> Node<'t> {
    let mut span = node;
    let mut up = 1;
    if let Some(parent) = w.ancestor(up)
        && matches!(
            parent.kind(),
            "lexical_declaration" | "variable_declaration"
        )
    {
        if parent.named_child_count() != 1 {
            return span;
        }
        span = parent;
        up += 1;
    }
    if let Some(parent) = w.ancestor(up)
        && matches!(parent.kind(), "export_statement" | "ambient_declaration")
    {
        span = parent;
    }
    span
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, field: Option<&'t str>) -> Flow {
    match node.kind() {
        "function_declaration" | "generator_function_declaration" | "function_signature" => {
            let span = decl_span(w, node);
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, "function", name, body, Some(ScopeKind::Func));
        }
        "class_declaration" | "abstract_class_declaration" | "class" => {
            let span = decl_span(w, node);
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, "class", name, body, Some(ScopeKind::Type));
        }
        "interface_declaration" => {
            let span = decl_span(w, node);
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, "interface", name, body, Some(ScopeKind::Type));
        }
        "type_alias_declaration" => {
            let span = decl_span(w, node);
            let name = field_text(w, node, "name");
            w.add_sym(span, span, "type", name, None, None);
        }
        "enum_declaration" => {
            let span = decl_span(w, node);
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, "enum", name, body, Some(ScopeKind::Type));
        }
        "internal_module" | "module" => {
            let span = decl_span(w, node);
            let name = compact(field_text(w, node, "name"));
            let name = name.trim_matches(['"', '\'']);
            let body = node.child_by_field_name("body");
            w.add_sym(span, span, "module", name, body, Some(ScopeKind::Module));
        }
        "method_definition" | "method_signature" | "abstract_method_signature" => {
            let in_class = matches!(
                w.parent_kind(),
                "class_body" | "interface_body" | "object_type"
            );
            let kind = if in_class && w.in_type() {
                "method"
            } else {
                "function"
            };
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, kind, name, body, Some(ScopeKind::Func));
        }
        "public_field_definition" | "field_definition" if w.parent_kind() == "class_body" => {
            let name = match node.child_by_field_name("name") {
                Some(name) => w.text(name),
                None => field_text(w, node, "property"),
            };
            match node.child_by_field_name("value") {
                Some(value) if is_function_value(value.kind()) => {
                    let body = value.child_by_field_name("body");
                    w.add_sym(node, node, "method", name, body, Some(ScopeKind::Func));
                }
                _ => {
                    w.add_sym(node, node, "field", name, None, None);
                }
            }
        }
        "property_signature" if w.parent_kind() == "interface_body" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "field", name, None, None);
        }
        "property_identifier" if w.parent_kind() == "enum_body" => {
            w.add_sym(node, node, "const", w.text(node), None, None);
        }
        "enum_assignment" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "variable_declarator" => variable(w, node),
        "assignment_expression" if !w.in_func() => assigned_function(w, node),
        "import_statement" => {
            import(w, node);
            return Flow::Skip;
        }
        "export_statement" => {
            if let Some(source) = node.child_by_field_name("source")
                && let Some(module) = string_literal(w, source)
            {
                let mut any = false;
                for clause in named_children(node) {
                    if clause.kind() != "export_clause" {
                        continue;
                    }
                    for spec in named_children(clause) {
                        let name = field_text(w, spec, "name");
                        if !name.is_empty() {
                            w.add_ref("import", &format!("{module}#{name}"), spec);
                            any = true;
                        }
                    }
                }
                if !any {
                    w.add_ref("import", &format!("{module}#*"), source);
                }
            }
        }
        "call_expression" => call(w, node),
        "new_expression" => {
            if let Some(constructor) = node.child_by_field_name("constructor")
                && let Some(name) = dotted(w, constructor)
            {
                w.add_ref("call", &name, constructor);
            }
        }
        "jsx_opening_element" | "jsx_self_closing_element" => {
            // A component is used where it is rendered; lower-case tags are HTML.
            if let Some(name) = node.child_by_field_name("name") {
                let text = compact(w.text(name));
                if text.chars().next().is_some_and(|c| c.is_uppercase()) {
                    w.add_ref("call", &text, name);
                }
            }
        }
        "type_identifier" => {
            let defines = field == Some("name")
                && matches!(
                    w.parent_kind(),
                    "class_declaration"
                        | "abstract_class_declaration"
                        | "class"
                        | "interface_declaration"
                        | "type_alias_declaration"
                        | "type_parameter"
                );
            if !defines {
                w.add_ref("type", w.text(node), node);
            }
        }
        "nested_type_identifier" => {
            w.add_ref("type", &compact(w.text(node)), node);
            return Flow::Skip;
        }
        "extends_clause" => {
            if let Some(value) = node.child_by_field_name("value")
                && let Some(name) = dotted(w, value)
            {
                w.add_ref("type", &name, value);
            }
        }
        "class_heritage" => {
            // The JavaScript grammar puts the superclass expression right here.
            for child in named_children(node) {
                if matches!(child.kind(), "identifier" | "member_expression")
                    && let Some(name) = dotted(w, child)
                {
                    w.add_ref("type", &name, child);
                }
            }
        }
        _ => {}
    }
    Flow::Descend
}

/// `a.b.c` for a chain of plain member accesses on a name or `this`, up to four parts.
fn dotted(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let mut cur = node;
    for _ in 0..4 {
        match cur.kind() {
            "identifier" | "this" | "super" => return Some(compact(w.text(node))),
            "member_expression" => {
                if cur.child_by_field_name("property")?.kind() != "property_identifier" {
                    return None;
                }
                cur = cur.child_by_field_name("object")?;
            }
            _ => return None,
        }
    }
    None
}

/// The module a `require("x")` or `import("x")` call names.
fn required_module(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    if node.kind() != "call_expression" {
        return None;
    }
    let function = node.child_by_field_name("function")?;
    if !matches!(w.text(function), "require" | "import") {
        return None;
    }
    let first = node.child_by_field_name("arguments")?.named_child(0)?;
    string_literal(w, first)
}

fn variable<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(name) = node.child_by_field_name("name") else {
        return;
    };
    let value = node.child_by_field_name("value");
    // `const x = require("m")`, `const { a, b: c } = require("m")`, with or without
    // `await import("m")`.
    let required = value.and_then(|v| {
        let call = if v.kind() == "await_expression" {
            v.named_child(0)?
        } else {
            v
        };
        required_module(w, call)
    });
    if let Some(module) = required {
        match name.kind() {
            "identifier" => {
                let text = format!("{module}#* as {}", w.text(name));
                w.add_ref("import", &text, name);
            }
            "object_pattern" => {
                for part in named_children(name) {
                    match part.kind() {
                        "shorthand_property_identifier_pattern" => {
                            w.add_ref("import", &format!("{module}#{}", w.text(part)), part);
                        }
                        "pair_pattern" => {
                            let key = field_text(w, part, "key");
                            let alias = field_text(w, part, "value");
                            if !key.is_empty() && !alias.is_empty() {
                                w.add_ref("import", &format!("{module}#{key} as {alias}"), part);
                            }
                        }
                        _ => {}
                    }
                }
            }
            _ => {}
        }
        return;
    }
    if name.kind() != "identifier" {
        return;
    }
    let span = decl_span(w, node);
    let text = w.text(name);
    match value {
        Some(value) if is_function_value(value.kind()) => {
            let body = value.child_by_field_name("body");
            w.add_sym(span, span, "function", text, body, Some(ScopeKind::Func));
        }
        Some(value) if value.kind() == "class" => {
            let body = value.child_by_field_name("body");
            w.add_sym(span, span, "class", text, body, Some(ScopeKind::Type));
        }
        _ if !w.in_func() => {
            let is_const = w.parent().is_some_and(|p| {
                p.kind() == "lexical_declaration" && w.text(p).starts_with("const")
            });
            let kind = if is_const { "const" } else { "var" };
            w.add_sym(span, span, kind, text, None, None);
        }
        _ => {}
    }
}

/// `exports.name = function ...`, `module.exports.name = ...` and
/// `Type.prototype.name = function ...` at the top level.
fn assigned_function<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let (Some(left), Some(right)) = (
        node.child_by_field_name("left"),
        node.child_by_field_name("right"),
    ) else {
        return;
    };
    if left.kind() != "member_expression" || !is_function_value(right.kind()) {
        return;
    }
    let name = field_text(w, left, "property");
    let Some(object) = left.child_by_field_name("object") else {
        return;
    };
    let body = right.child_by_field_name("body");
    let object_text = compact(w.text(object));
    if let Some(owner) = object_text.strip_suffix(".prototype")
        && !owner.is_empty()
        && !owner.contains('.')
    {
        w.push_virtual_scope(ScopeKind::Type, owner);
        w.add_sym(node, node, "method", name, body, Some(ScopeKind::Func));
    } else if matches!(object_text.as_str(), "exports" | "module.exports") {
        w.add_sym(node, node, "function", name, body, Some(ScopeKind::Func));
    }
}

fn import<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(source) = node.child_by_field_name("source") else {
        return;
    };
    let Some(module) = string_literal(w, source) else {
        return;
    };
    let mut any = false;
    for clause in named_children(node) {
        if clause.kind() != "import_clause" {
            continue;
        }
        for part in named_children(clause) {
            match part.kind() {
                "identifier" => {
                    let text = format!("{module}#default as {}", w.text(part));
                    w.add_ref("import", &text, part);
                    any = true;
                }
                "namespace_import" => {
                    if let Some(name) = part.named_child(0) {
                        let text = format!("{module}#* as {}", w.text(name));
                        w.add_ref("import", &text, part);
                        any = true;
                    }
                }
                "named_imports" => {
                    for spec in named_children(part) {
                        let name = field_text(w, spec, "name");
                        let alias = field_text(w, spec, "alias");
                        if name.is_empty() {
                            continue;
                        }
                        let text = if alias.is_empty() {
                            format!("{module}#{name}")
                        } else {
                            format!("{module}#{name} as {alias}")
                        };
                        w.add_ref("import", &text, spec);
                        any = true;
                    }
                }
                _ => {}
            }
        }
    }
    if !any {
        w.add_ref("import", &module, source);
    }
}

fn call<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(function) = node.child_by_field_name("function") else {
        return;
    };
    let args = node
        .child_by_field_name("arguments")
        .map(named_children)
        .unwrap_or_default();
    let first = args.first().copied();
    let literal = first.and_then(|f| string_literal(w, f));
    if matches!(function.kind(), "identifier" | "import")
        && matches!(w.text(function), "require" | "import")
    {
        // Bound to a name, it was recorded with the name.
        let bound = w.parent_kind() == "variable_declarator"
            || (w.parent_kind() == "await_expression"
                && w.ancestor(2)
                    .is_some_and(|n| n.kind() == "variable_declarator"));
        if let (Some(module), Some(first), false) = (literal, first, bound) {
            w.add_ref("import", &module, first);
        }
        return;
    }
    let (name, at) = match function.kind() {
        "identifier" => (w.text(function).to_string(), function),
        "member_expression" => match dotted(w, function) {
            Some(name) => (name, function),
            None => match function.child_by_field_name("property") {
                // A method of whatever the expression gives: `.name`.
                Some(property) if property.kind() == "property_identifier" => {
                    (format!(".{}", w.text(property)), property)
                }
                _ => return,
            },
        },
        _ => return,
    };
    w.add_ref("call", &name, at);
    let (Some(first), Some(literal)) = (first, literal) else {
        return;
    };
    // Express and its relatives: `app.get("/path", ..., handler)`.
    if function.kind() == "member_expression"
        && args.len() >= 2
        && literal.starts_with('/')
        && let Some(method) = http_method(field_text(w, function, "property"))
        && let Some(object) = function.child_by_field_name("object")
        && is_router_name(&compact(w.text(object)))
    {
        let last = args[args.len() - 1];
        let handler = if last.kind() == "identifier" {
            Handler::Named(w.text(last))
        } else {
            Handler::None
        };
        w.add_route(&literal, Some(method), first, handler);
    } else if is_client_call(&name, &literal) {
        w.add_ref("client_url", &literal, first);
    }
}
