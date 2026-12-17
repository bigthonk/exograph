//! Python.
//!
//! Import references are dotted paths, one per imported name: `import a.b as c` is
//! `a.b as c`, `from a.b import c` is `a.b.c`, `from . import x` is `.x`, and
//! `from a import *` is `a.*`. A decorated definition's span starts at its first
//! decorator. A docstring is the doc span.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["comment"],
    transparent: &["decorator"],
    wrappers: &["decorated_definition"],
};

fn field_text<'a>(w: &Walker<'a, '_>, node: Node<'_>, field: &str) -> &'a str {
    node.child_by_field_name(field)
        .map(|n| w.text(n))
        .unwrap_or("")
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, _field: Option<&'t str>) -> Flow {
    match node.kind() {
        "function_definition" | "class_definition" => {
            let is_class = node.kind() == "class_definition";
            let kind = if is_class {
                "class"
            } else if w.in_type() {
                "method"
            } else {
                "function"
            };
            let scope = if is_class {
                ScopeKind::Type
            } else {
                ScopeKind::Func
            };
            let span = match w.parent() {
                Some(parent) if parent.kind() == "decorated_definition" => parent,
                _ => node,
            };
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            let sym = w.add_sym(span, node, kind, name, body, Some(scope));
            // A docstring: the first statement of the body, when it is a string.
            if let (Some(sym), Some(body)) = (sym, body)
                && let Some(first) = body.named_child(0)
                && first.kind() == "expression_statement"
                && let Some(string) = first.named_child(0)
                && matches!(string.kind(), "string" | "concatenated_string")
            {
                w.set_doc(sym, string);
            }
            if is_class && let Some(bases) = node.child_by_field_name("superclasses") {
                for base in named_children(bases) {
                    if matches!(base.kind(), "identifier" | "attribute") {
                        w.add_ref("type", &compact(w.text(base)), base);
                    }
                }
            }
        }
        "assignment" if !w.in_func() && w.parent_kind() == "expression_statement" => {
            if let Some(left) = node.child_by_field_name("left")
                && left.kind() == "identifier"
            {
                let name = w.text(left);
                let kind = if w.in_type() {
                    "field"
                } else if is_constant_name(name) {
                    "const"
                } else {
                    "var"
                };
                w.add_sym(node, node, kind, name, None, None);
            }
        }
        "import_statement" => {
            for name in children_by_field(node, "name") {
                import_name(w, "", name);
            }
            return Flow::Skip;
        }
        "import_from_statement" => {
            let module = compact(field_text(w, node, "module_name"));
            let mut any = false;
            for name in children_by_field(node, "name") {
                import_name(w, &module, name);
                any = true;
            }
            if !any && !module.is_empty() {
                // `from a import *`
                let star = if module.ends_with('.') { "*" } else { ".*" };
                w.add_ref("import", &format!("{module}{star}"), node);
            }
            return Flow::Skip;
        }
        "call" => call(w, node),
        "decorator" => route_decorator(w, node),
        "type" => {
            type_refs(w, node);
            return Flow::Skip;
        }
        _ => {}
    }
    Flow::Descend
}

fn is_constant_name(name: &str) -> bool {
    name.chars().any(|c| c.is_ascii_uppercase())
        && name
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
}

fn children_by_field<'t>(node: Node<'t>, field: &str) -> Vec<Node<'t>> {
    let mut cursor = node.walk();
    node.children_by_field_name(field, &mut cursor)
        .filter(|n| n.is_named())
        .collect()
}

/// `module` is the `from` part, empty for a plain `import`.
fn import_name<'t>(w: &mut Walker<'_, 't>, module: &str, name: Node<'t>) {
    let (path, alias) = match name.kind() {
        "aliased_import" => (
            compact(field_text(w, name, "name")),
            Some(field_text(w, name, "alias")),
        ),
        _ => (compact(w.text(name)), None),
    };
    if path.is_empty() {
        return;
    }
    let mut full = if module.is_empty() {
        path
    } else if module.ends_with('.') {
        format!("{module}{path}")
    } else {
        format!("{module}.{path}")
    };
    if let Some(alias) = alias.filter(|a| !a.is_empty()) {
        full = format!("{full} as {alias}");
    }
    w.add_ref("import", &full, name);
}

/// `a.b.c` when the node is a chain of plain attribute accesses on a name, up to four
/// parts; otherwise `None`.
fn dotted(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let mut cur = node;
    for _ in 0..4 {
        match cur.kind() {
            "identifier" => return Some(compact(w.text(node))),
            "attribute" => cur = cur.child_by_field_name("object")?,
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
        "attribute" => match dotted(w, function) {
            Some(name) => (name, function),
            None => match function.child_by_field_name("attribute") {
                // A method of whatever the expression gives: `.name`.
                Some(attribute) => (format!(".{}", w.text(attribute)), attribute),
                None => return,
            },
        },
        _ => return,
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

/// Flask and FastAPI: `@app.route("/x", methods=["GET"])`, `@router.get("/x")`.
fn route_decorator<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(call) = node.named_child(0).filter(|n| n.kind() == "call") else {
        return;
    };
    let Some(function) = call
        .child_by_field_name("function")
        .filter(|f| f.kind() == "attribute")
    else {
        return;
    };
    let verb = field_text(w, function, "attribute");
    let args = call
        .child_by_field_name("arguments")
        .map(named_children)
        .unwrap_or_default();
    let Some(first) = args.first().copied() else {
        return;
    };
    let Some(path) = string_literal(w, first).filter(|p| p.starts_with('/')) else {
        return;
    };
    if let Some(method) = http_method(verb) {
        w.add_route(&path, Some(method), first, Handler::Next);
        return;
    }
    if !matches!(verb, "route" | "api_route") {
        return;
    }
    // `methods=[...]`; Flask's default is GET.
    let mut methods: Vec<&'static str> = Vec::new();
    for arg in &args {
        if arg.kind() == "keyword_argument"
            && field_text(w, *arg, "name") == "methods"
            && let Some(value) = arg.child_by_field_name("value")
        {
            for item in named_children(value) {
                if let Some(method) = string_literal(w, item).and_then(|m| http_method(&m)) {
                    methods.push(method);
                }
            }
        }
    }
    if methods.is_empty() {
        methods.push("GET");
    }
    for method in methods {
        w.add_route(&path, Some(method), first, Handler::Next);
    }
}

/// Every name inside a type annotation is a type reference.
fn type_refs<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let mut stack = vec![node];
    let mut seen = 0usize;
    while let Some(cur) = stack.pop() {
        seen += 1;
        if seen > 256 {
            return;
        }
        match cur.kind() {
            "identifier" => w.add_ref("type", w.text(cur), cur),
            "attribute" => w.add_ref("type", &compact(w.text(cur)), cur),
            "string" => {}
            _ => {
                for child in named_children(cur).into_iter().rev() {
                    stack.push(child);
                }
            }
        }
    }
}
