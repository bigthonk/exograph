//! Rust.
//!
//! Methods of `impl Type` and `impl Trait for Type` are `Type.method`. Import references
//! are full `use` paths, one per imported name: `a::b::c`, `a::b::c as d`, `a::b::*`.
//! Calls are the callee as written when it is a plain path (`util::round`, `self.price`,
//! `Client::new`), else `.name` for a method of some other expression; a macro call ends
//! in `!`.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["line_comment", "block_comment"],
    transparent: &["attribute_item"],
    wrappers: &[],
};

fn field_text<'a>(w: &Walker<'a, '_>, node: Node<'_>, field: &str) -> &'a str {
    node.child_by_field_name(field)
        .map(|n| w.text(n))
        .unwrap_or("")
}

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, field: Option<&'t str>) -> Flow {
    match node.kind() {
        "function_item" | "function_signature_item" => {
            let kind = if w.in_type() { "method" } else { "function" };
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, kind, name, body, Some(ScopeKind::Func));
        }
        "struct_item" | "union_item" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "struct", name, body, Some(ScopeKind::Type));
        }
        "enum_item" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "enum", name, body, Some(ScopeKind::Type));
        }
        "trait_item" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "trait", name, body, Some(ScopeKind::Type));
        }
        "type_item" | "associated_type" if !w.in_func() => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "type", name, None, None);
        }
        "mod_item" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "module", name, body, Some(ScopeKind::Module));
        }
        "const_item" if !w.in_func() => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "static_item" if !w.in_func() => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "var", name, None, None);
        }
        "macro_definition" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "macro", name, None, None);
            // The rules of a macro are patterns, not code.
            return Flow::Skip;
        }
        "enum_variant" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "field_declaration"
            if w.parent_kind() == "field_declaration_list"
                && matches!(w.grandparent_kind(), "struct_item" | "union_item") =>
        {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "field", name, None, None);
        }
        "impl_item" => {
            if let Some(name) = node
                .child_by_field_name("type")
                .and_then(|t| type_name(w, t))
            {
                w.push_virtual_scope(ScopeKind::Type, &name);
            }
        }
        "use_declaration" => {
            if let Some(argument) = node.child_by_field_name("argument") {
                use_paths(w, argument);
            }
            return Flow::Skip;
        }
        "call_expression" => call(w, node),
        "macro_invocation" => {
            if let Some(name) = node
                .child_by_field_name("macro")
                .and_then(|m| path_text(w, m).map(|p| (p, m)))
            {
                w.add_ref("call", &format!("{}!", name.0), name.1);
            }
        }
        "token_tree" => calls_in_tokens(w, node),
        "attribute_item" => {
            route_attribute(w, node);
            return Flow::Skip;
        }
        "type_identifier" => {
            let text = w.text(node);
            let defines = field == Some("name") && w.parent_kind() != "struct_expression";
            if !defines && text != "Self" {
                w.add_ref("type", text, node);
            }
        }
        "scoped_type_identifier" => {
            if let Some(path) = path_text(w, node) {
                w.add_ref("type", &path, node);
            }
            return Flow::Skip;
        }
        _ => {}
    }
    Flow::Descend
}

/// The name of the type an `impl` is for: `Client` for `Client<T>`, `&mut Client` and
/// `crate::Client`.
fn type_name(w: &Walker<'_, '_>, mut node: Node<'_>) -> Option<String> {
    for _ in 0..8 {
        match node.kind() {
            "type_identifier" | "primitive_type" => return Some(w.text(node).to_string()),
            "generic_type" | "reference_type" | "pointer_type" => {
                node = node.child_by_field_name("type")?;
            }
            "scoped_type_identifier" => node = node.child_by_field_name("name")?,
            _ => return None,
        }
    }
    None
}

/// A path as written, without generic arguments: `Client::<u32>::new` is `Client::new`.
/// `None` when the node is not a plain path.
fn path_text(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let mut parts: Vec<&str> = Vec::new();
    let mut cur = node;
    for _ in 0..32 {
        match cur.kind() {
            "identifier" | "type_identifier" | "self" | "super" | "crate" | "metavariable"
            | "primitive_type" => {
                parts.push(w.text(cur));
                parts.reverse();
                return Some(parts.join("::"));
            }
            "scoped_identifier" | "scoped_type_identifier" => {
                parts.push(w.text(cur.child_by_field_name("name")?));
                match cur.child_by_field_name("path") {
                    Some(path) => cur = path,
                    None => {
                        // A leading `::`.
                        parts.reverse();
                        return Some(parts.join("::"));
                    }
                }
            }
            "generic_type" => cur = cur.child_by_field_name("type")?,
            "bracketed_type" => return None,
            _ => return None,
        }
    }
    None
}

/// The name of what a call calls.
fn callee(w: &Walker<'_, '_>, mut function: Node<'_>) -> Option<String> {
    for _ in 0..4 {
        match function.kind() {
            "identifier" => return Some(w.text(function).to_string()),
            "scoped_identifier" => return path_text(w, function),
            "generic_function" => function = function.child_by_field_name("function")?,
            "field_expression" => {
                let name = field_text(w, function, "field");
                if name.is_empty() {
                    return None;
                }
                let value = function.child_by_field_name("value")?;
                return Some(match value.kind() {
                    "self" | "identifier" => format!("{}.{name}", w.text(value)),
                    "field_expression" => {
                        // One more level when it is plain: `self.client.get`.
                        let inner = value.child_by_field_name("value");
                        match inner.map(|n| n.kind()) {
                            Some("self" | "identifier") => {
                                format!("{}.{name}", compact(w.text(value)))
                            }
                            _ => format!(".{name}"),
                        }
                    }
                    // A method of whatever the expression gives: `.name`.
                    _ => format!(".{name}"),
                });
            }
            _ => return None,
        }
    }
    None
}

fn call<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(function) = node.child_by_field_name("function") else {
        return;
    };
    let Some(name) = callee(w, function) else {
        return;
    };
    // A method call is located at the method's name, a path call at the whole path.
    let at = match function.child_by_field_name("field") {
        Some(field) if name.starts_with('.') => field,
        _ => function,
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
    let last = name.rsplit(['.', ':']).next().unwrap_or("");
    if last == "route" && literal.starts_with('/') && args.len() >= 2 {
        // axum: `.route("/path", get(handler).post(other))`.
        let methods = routing_methods(w, args[1]);
        if methods.is_empty() {
            w.add_route(&literal, None, first, Handler::None);
        }
        for (method, handler) in methods {
            let handler = match &handler {
                Some(name) => Handler::Named(name),
                None => Handler::None,
            };
            w.add_route(&literal, Some(method), first, handler);
        }
    } else if is_client_call(&name, &literal) {
        w.add_ref("client_url", &literal, first);
    }
}

/// The methods and handlers of `get(show).post(create)`, in the order written.
fn routing_methods(w: &Walker<'_, '_>, node: Node<'_>) -> Vec<(&'static str, Option<String>)> {
    let mut found = Vec::new();
    let mut cur = node;
    for _ in 0..8 {
        if cur.kind() != "call_expression" {
            break;
        }
        let Some(function) = cur.child_by_field_name("function") else {
            break;
        };
        let handler = cur
            .child_by_field_name("arguments")
            .and_then(|a| a.named_child(0))
            .and_then(|h| path_text(w, h))
            .map(|p| p.rsplit("::").next().unwrap_or("").to_string());
        match function.kind() {
            "identifier" | "scoped_identifier" => {
                let name = path_text(w, function).unwrap_or_default();
                let last = name.rsplit("::").next().unwrap_or("");
                if let Some(method) = http_method(last) {
                    found.push((method, handler));
                }
                break;
            }
            "field_expression" => {
                if let Some(method) = http_method(field_text(w, function, "field")) {
                    found.push((method, handler));
                }
                match function.child_by_field_name("value") {
                    Some(value) => cur = value,
                    None => break,
                }
            }
            _ => break,
        }
    }
    found.reverse();
    found
}

/// actix-web and rocket: `#[get("/path")]` on the handler that follows.
fn route_attribute<'t>(w: &mut Walker<'_, 't>, node: Node<'t>) {
    let Some(attribute) = named_children(node)
        .into_iter()
        .find(|n| n.kind() == "attribute")
    else {
        return;
    };
    let Some(path) = attribute.named_child(0).and_then(|p| path_text(w, p)) else {
        return;
    };
    let Some(method) = http_method(path.rsplit("::").next().unwrap_or("")) else {
        return;
    };
    let Some(literal) = attribute
        .child_by_field_name("arguments")
        .and_then(|args| args.named_child(0))
    else {
        return;
    };
    if let Some(text) = string_literal(w, literal)
        && text.starts_with('/')
    {
        w.add_route(&text, Some(method), literal, Handler::Next);
    }
}

/// Macro arguments are tokens, not expressions, so a call inside `println!(...)` is not
/// a call node. An identifier directly followed by a parenthesised group is taken as
/// one: `total(&client, 3)` in `println!("{}", total(&client, 3))`.
fn calls_in_tokens<'t>(w: &mut Walker<'_, 't>, tree: Node<'t>) {
    let mut cursor = tree.walk();
    let children: Vec<Node<'t>> = tree.children(&mut cursor).collect();
    for (i, child) in children.iter().enumerate() {
        if child.kind() != "identifier" {
            continue;
        }
        let Some(next) = children.get(i + 1) else {
            continue;
        };
        let opens_paren = next.kind() == "token_tree"
            && w.src.get(next.start_byte()) == Some(&b'(')
            && next.start_byte() == child.end_byte();
        if !opens_paren {
            continue;
        }
        // `a::b(` reads backwards as identifier, `::`, identifier.
        let mut start = i;
        while start >= 2
            && children[start - 1].kind() == "::"
            && matches!(
                children[start - 2].kind(),
                "identifier" | "crate" | "self" | "super"
            )
        {
            start -= 2;
        }
        let name: Vec<&str> = (start..=i)
            .step_by(2)
            .map(|k| w.text(children[k]))
            .collect();
        let mut name = name.join("::");
        if start == i && i >= 1 && children[i - 1].kind() == "." {
            name = if i >= 2 && children[i - 2].kind() == "self" {
                format!("self.{name}")
            } else {
                format!(".{name}")
            };
        }
        w.add_ref("call", &name, *child);
    }
}

/// One import reference per name a `use` brings in.
fn use_paths<'t>(w: &mut Walker<'_, 't>, argument: Node<'t>) {
    let join = |prefix: &str, rest: &str| {
        if prefix.is_empty() {
            rest.to_string()
        } else if rest.is_empty() {
            prefix.to_string()
        } else {
            format!("{prefix}::{rest}")
        }
    };
    let mut stack: Vec<(Node<'t>, String)> = vec![(argument, String::new())];
    while let Some((node, prefix)) = stack.pop() {
        match node.kind() {
            // `use a::{self, b}` imports `a` itself.
            "self" if !prefix.is_empty() => w.add_ref("import", &prefix, node),
            "identifier" | "crate" | "self" | "super" | "metavariable" | "scoped_identifier" => {
                w.add_ref("import", &join(&prefix, &compact(w.text(node))), node);
            }
            "use_wildcard" => {
                w.add_ref("import", &join(&prefix, &compact(w.text(node))), node);
            }
            "use_as_clause" => {
                let path = compact(field_text(w, node, "path"));
                let alias = field_text(w, node, "alias");
                if !path.is_empty() && !alias.is_empty() {
                    w.add_ref(
                        "import",
                        &format!("{} as {alias}", join(&prefix, &path)),
                        node,
                    );
                }
            }
            "scoped_use_list" => {
                let prefix = join(&prefix, &compact(field_text(w, node, "path")));
                if let Some(list) = node.child_by_field_name("list") {
                    stack.push((list, prefix));
                }
            }
            "use_list" => {
                for child in named_children(node).into_iter().rev() {
                    stack.push((child, prefix.clone()));
                }
            }
            _ => {}
        }
    }
}
