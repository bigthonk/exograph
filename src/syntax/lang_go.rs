//! Go.
//!
//! A method is `Receiver.Name`. The `package` clause is a `module` symbol that encloses
//! nothing, so qualified names stay short and an import has something to point at.
//! Import references are import paths, `path as alias` when renamed. Predeclared types
//! (`int`, `string`, `error`, ...) are not references.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["comment"],
    transparent: &[],
    wrappers: &[
        "type_declaration",
        "const_declaration",
        "var_declaration",
        "var_spec_list",
    ],
};

const PREDECLARED: [&str; 22] = [
    "any",
    "bool",
    "byte",
    "comparable",
    "complex128",
    "complex64",
    "error",
    "float32",
    "float64",
    "int",
    "int16",
    "int32",
    "int64",
    "int8",
    "rune",
    "string",
    "uint",
    "uint16",
    "uint32",
    "uint64",
    "uint8",
    "uintptr",
];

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

/// A declaration with one spec covers the keyword too: `type X struct {...}`.
fn spec_span<'t>(w: &Walker<'_, 't>, node: Node<'t>) -> Node<'t> {
    match w.parent() {
        Some(parent)
            if matches!(
                parent.kind(),
                "type_declaration" | "const_declaration" | "var_declaration"
            ) && parent.named_child_count() == 1 =>
        {
            parent
        }
        _ => node,
    }
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, field: Option<&'t str>) -> Flow {
    match node.kind() {
        "package_clause" => {
            if let Some(name) = node.named_child(0) {
                w.add_sym(node, node, "module", w.text(name), None, None);
            }
        }
        "function_declaration" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "function", name, body, Some(ScopeKind::Func));
        }
        "method_declaration" => {
            if let Some(receiver) = node
                .child_by_field_name("receiver")
                .and_then(|r| r.named_child(0))
                .and_then(|p| p.child_by_field_name("type"))
                .and_then(|t| receiver_type(w, t))
            {
                w.push_virtual_scope(ScopeKind::Type, &receiver);
            }
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "method", name, body, Some(ScopeKind::Func));
        }
        "type_spec" | "type_alias" => {
            let span = spec_span(w, node);
            let name = field_text(w, node, "name");
            let ty = node.child_by_field_name("type");
            match ty.map(|t| t.kind()) {
                Some("struct_type") => {
                    let body = ty.and_then(|t| t.named_child(0));
                    w.add_sym(span, span, "struct", name, body, Some(ScopeKind::Type));
                }
                Some("interface_type") => {
                    // The signature ends at the opening brace.
                    let open = ty.map(|t| t.start_byte() + "interface".len()).unwrap_or(0);
                    w.add_sym_at(
                        span,
                        span.start_byte(),
                        open,
                        "interface",
                        name,
                        Some(ScopeKind::Type),
                    );
                }
                _ => {
                    w.add_sym(span, span, "type", name, None, None);
                }
            }
        }
        "field_declaration" if w.in_type() && w.parent_kind() == "field_declaration_list" => {
            for name in children_by_field(node, "name") {
                w.add_sym(node, node, "field", w.text(name), None, None);
            }
        }
        "method_elem" | "method_spec" if w.in_type() => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "method", name, None, None);
        }
        "const_spec" | "var_spec" if !w.in_func() => {
            let kind = if node.kind() == "const_spec" {
                "const"
            } else {
                "var"
            };
            let span = spec_span(w, node);
            for name in children_by_field(node, "name") {
                w.add_sym(span, span, kind, w.text(name), None, None);
            }
        }
        "import_spec" => {
            if let Some(path) = node
                .child_by_field_name("path")
                .and_then(|p| string_literal(w, p))
            {
                let alias = field_text(w, node, "name");
                if alias.is_empty() {
                    w.add_ref("import", &path, node);
                } else {
                    w.add_ref("import", &format!("{path} as {alias}"), node);
                }
            }
            return Flow::Skip;
        }
        "call_expression" => call(w, node),
        "type_identifier" => {
            let defines =
                field == Some("name") && matches!(w.parent_kind(), "type_spec" | "type_alias");
            let text = w.text(node);
            if !defines && !PREDECLARED.contains(&text) {
                w.add_ref("type", text, node);
            }
        }
        "qualified_type" => {
            w.add_ref("type", &compact(w.text(node)), node);
            return Flow::Skip;
        }
        _ => {}
    }
    Flow::Descend
}

/// `Client` for the receivers `Client`, `*Client` and `Pair[K, V]`.
fn receiver_type(w: &Walker<'_, '_>, mut node: Node<'_>) -> Option<String> {
    for _ in 0..6 {
        match node.kind() {
            "type_identifier" => return Some(w.text(node).to_string()),
            "generic_type" => node = node.child_by_field_name("type")?,
            "pointer_type" | "parenthesized_type" => node = node.named_child(0)?,
            _ => return None,
        }
    }
    None
}

fn dotted(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let mut cur = node;
    for _ in 0..4 {
        match cur.kind() {
            "identifier" => return Some(compact(w.text(node))),
            "selector_expression" => cur = cur.child_by_field_name("operand")?,
            _ => return None,
        }
    }
    None
}

fn call<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(function) = node.child_by_field_name("function") else {
        return;
    };
    let (name, at) = match function.kind() {
        "identifier" => (w.text(function).to_string(), function),
        "selector_expression" => match dotted(w, function) {
            Some(name) => (name, function),
            None => match function.child_by_field_name("field") {
                // A method of whatever the expression gives: `.name`.
                Some(field) => (format!(".{}", w.text(field)), field),
                None => return,
            },
        },
        _ => return,
    };
    w.add_ref("call", &name, at);
    let args = node
        .child_by_field_name("arguments")
        .map(named_children)
        .unwrap_or_default();
    let Some(first) = args.first().copied() else {
        return;
    };
    let Some(literal) = string_literal(w, first) else {
        return;
    };
    let last = name.rsplit('.').next().unwrap_or("");
    // net/http and the routers shaped like it: `mux.HandleFunc("/path", handler)`,
    // `r.GET("/path", handler)`. Go 1.22 patterns may start with the method.
    let registers = matches!(last, "HandleFunc" | "Handle") || http_method(last).is_some();
    if registers && args.len() >= 2 && name.contains('.') {
        let (method, path) = match literal.split_once(' ') {
            Some((method, path)) if http_method(method).is_some() => (http_method(method), path),
            _ => (http_method(last), literal.as_str()),
        };
        if path.starts_with('/') {
            let handler = dotted(w, args[args.len() - 1]);
            let handler = handler
                .as_deref()
                .map(|h| h.rsplit('.').next().unwrap_or(h));
            let handler = match handler {
                Some(name) => Handler::Named(name),
                None => Handler::None,
            };
            w.add_route(path, method, first, handler);
            return;
        }
    }
    if is_client_call(&name, &literal) {
        w.add_ref("client_url", &literal, first);
    }
}
