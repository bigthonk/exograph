//! Ruby.
//!
//! `class A::B` is `A.B`. `attr_accessor :x` declares a `field`. Import references are
//! the argument of `require`, and of `require_relative` with `./` put in front when it
//! is not already relative, so the two can be told apart. A bare word is a local
//! variable or a call and is not taken as either.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["comment"],
    transparent: &[],
    wrappers: &[],
};

fn field_text<'a>(w: &Walker<'a, '_>, node: Node<'_>, field: &str) -> &'a str {
    node.child_by_field_name(field)
        .map(|n| w.text(n))
        .unwrap_or("")
}

/// Where a declaration's signature ends: before its body, else after its parameters or
/// its superclass, else after its name.
fn signature_end(node: Node<'_>) -> usize {
    if let Some(body) = node.child_by_field_name("body") {
        return body.start_byte();
    }
    ["parameters", "superclass", "name"]
        .iter()
        .find_map(|field| node.child_by_field_name(field))
        .map(|n| n.end_byte())
        .unwrap_or_else(|| node.end_byte())
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, _field: Option<&'t str>) -> Flow {
    match node.kind() {
        "module" | "class" => {
            let (kind, scope) = if node.kind() == "module" {
                ("module", ScopeKind::Module)
            } else {
                ("class", ScopeKind::Type)
            };
            // `class A::B::C` is declared inside `A.B`.
            let full = compact(field_text(w, node, "name"));
            let mut parts: Vec<&str> = full.split("::").filter(|p| !p.is_empty()).collect();
            let Some(name) = parts.pop() else {
                return Flow::Descend;
            };
            for part in parts {
                w.push_virtual_scope(ScopeKind::Module, part);
            }
            w.add_sym_at(
                node,
                node.start_byte(),
                signature_end(node),
                kind,
                name,
                Some(scope),
            );
            if let Some(superclass) = node
                .child_by_field_name("superclass")
                .and_then(|s| s.named_child(0))
                && matches!(superclass.kind(), "constant" | "scope_resolution")
            {
                w.add_ref("type", &compact(w.text(superclass)), superclass);
            }
        }
        "method" | "singleton_method" => {
            let kind = if node.kind() == "singleton_method"
                || matches!(w.scope_kind(), Some(ScopeKind::Type | ScopeKind::Module))
            {
                "method"
            } else {
                "function"
            };
            let name = field_text(w, node, "name");
            w.add_sym_at(
                node,
                node.start_byte(),
                signature_end(node),
                kind,
                name,
                Some(ScopeKind::Func),
            );
        }
        "assignment" if !w.in_func() => {
            if let Some(left) = node.child_by_field_name("left")
                && left.kind() == "constant"
            {
                w.add_sym(node, node, "const", w.text(left), None, None);
            }
        }
        "call" => call(w, node),
        _ => {}
    }
    Flow::Descend
}

fn call<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(method) = node.child_by_field_name("method") else {
        return;
    };
    if !matches!(method.kind(), "identifier" | "constant") {
        return;
    }
    let name = w.text(method);
    let receiver = node.child_by_field_name("receiver");
    let args = node
        .child_by_field_name("arguments")
        .map(named_children)
        .unwrap_or_default();
    let first = args.first().copied();
    let literal = first.and_then(|f| string_literal(w, f));
    if receiver.is_none() {
        match name {
            "require" | "require_relative" | "load" => {
                if let (Some(first), Some(path)) = (first, literal) {
                    let relative = name == "require_relative" && !path.starts_with('.');
                    let path = if relative { format!("./{path}") } else { path };
                    w.add_ref("import", &path, first);
                }
                return;
            }
            "attr_accessor" | "attr_reader" | "attr_writer" if w.in_type() => {
                for arg in &args {
                    if arg.kind() == "simple_symbol" {
                        w.add_sym(
                            *arg,
                            *arg,
                            "field",
                            w.text(*arg).trim_start_matches(':'),
                            None,
                            None,
                        );
                    }
                }
                return;
            }
            "include" | "extend" | "prepend" => {
                for arg in &args {
                    if matches!(arg.kind(), "constant" | "scope_resolution") {
                        w.add_ref("type", &compact(w.text(*arg)), *arg);
                    }
                }
                return;
            }
            _ => {}
        }
        // Sinatra and Rails routes: `get "/path" do ... end`, `get "/path", to: "c#a"`.
        if let (Some(method_name), Some(first), Some(path)) = (http_method(name), first, &literal)
            && path.starts_with('/')
        {
            w.add_route(path, Some(method_name), first, Handler::None);
            return;
        }
    }
    let (full, at) = match receiver {
        Some(receiver)
            if matches!(
                receiver.kind(),
                "constant" | "scope_resolution" | "self" | "identifier"
            ) =>
        {
            (format!("{}.{name}", compact(w.text(receiver))), method)
        }
        // A method of whatever the expression gives: `.name`.
        Some(_) => (format!(".{name}"), method),
        None => (name.to_string(), method),
    };
    w.add_ref("call", &full, at);
    if let (Some(first), Some(literal)) = (first, literal)
        && is_client_call(&full, &literal)
    {
        w.add_ref("client_url", &literal, first);
    }
}
