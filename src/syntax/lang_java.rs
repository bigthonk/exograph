//! Java.
//!
//! A constructor is a method named like its class. Overloads are symbols of their own
//! with the same qualified name. Import references are the imported path as written,
//! ending in `.*` for an on-demand import. Spring mapping annotations give routes, with
//! the class-level `@RequestMapping` path as a prefix.

use tree_sitter::Node;

use super::iface::{http_method, is_client_call};
use super::walk::{
    Flow, Handler, Rules, ScopeKind, Walker, compact, named_children, string_literal,
};

pub(crate) const RULES: Rules = Rules {
    enter,
    comments: &["line_comment", "block_comment"],
    transparent: &[],
    wrappers: &[],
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

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, _field: Option<&'t str>) -> Flow {
    match node.kind() {
        "class_declaration" | "record_declaration" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "class", name, body, Some(ScopeKind::Type));
            // The class-level mapping is a prefix of every route inside.
            if let Some((path, _, _)) = mappings(w, node).into_iter().next() {
                w.set_scope_data(path);
            }
        }
        "interface_declaration" | "annotation_type_declaration" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "interface", name, body, Some(ScopeKind::Type));
        }
        "enum_declaration" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "enum", name, body, Some(ScopeKind::Type));
        }
        "enum_constant" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "method_declaration"
        | "constructor_declaration"
        | "annotation_type_element_declaration" => {
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            let prefix = w.scope_data(ScopeKind::Type).to_string();
            let sym = w.add_sym(node, node, "method", name, body, Some(ScopeKind::Func));
            if let Some(sym) = sym {
                for (path, method, literal) in mappings(w, node) {
                    let full = format!(
                        "{}/{}",
                        prefix.trim_end_matches('/'),
                        path.trim_start_matches('/')
                    );
                    w.add_route(&full, method, literal, Handler::Sym(sym));
                }
            }
        }
        "field_declaration" | "constant_declaration" if w.in_type() => {
            let kind = if node.kind() == "constant_declaration" {
                "const"
            } else {
                "field"
            };
            for declarator in children_by_field(node, "declarator") {
                let name = field_text(w, declarator, "name");
                w.add_sym(node, node, kind, name, None, None);
            }
        }
        "import_declaration" => {
            let mut path = String::new();
            let mut star = false;
            for child in named_children(node) {
                match child.kind() {
                    "scoped_identifier" | "identifier" => path = compact(w.text(child)),
                    "asterisk" => star = true,
                    _ => {}
                }
            }
            if !path.is_empty() {
                if star {
                    path.push_str(".*");
                }
                w.add_ref("import", &path, node);
            }
            return Flow::Skip;
        }
        "method_invocation" => {
            let name = field_text(w, node, "name");
            let Some(name_node) = node.child_by_field_name("name") else {
                return Flow::Descend;
            };
            let object = node.child_by_field_name("object");
            let full = match object {
                Some(object) if is_plain_chain(object) => {
                    format!("{}.{name}", compact(w.text(object)))
                }
                // A method of whatever the expression gives: `.name`.
                Some(_) => format!(".{name}"),
                None => name.to_string(),
            };
            w.add_ref("call", &full, name_node);
            if let Some(first) = node
                .child_by_field_name("arguments")
                .and_then(|a| a.named_child(0))
                && let Some(literal) = string_literal(w, first)
                && is_client_call(&full, &literal)
            {
                w.add_ref("client_url", &literal, first);
            }
        }
        "object_creation_expression" => {
            if let Some(ty) = node.child_by_field_name("type")
                && let Some(name) = type_name(w, ty)
            {
                w.add_ref("call", &name, ty);
            }
        }
        "type_identifier" => {
            // `new Quote(1)` is a call of the constructor, recorded as one.
            let constructed = w.parent_kind() == "object_creation_expression"
                || (w.parent_kind() == "generic_type"
                    && w.grandparent_kind() == "object_creation_expression");
            if !constructed && w.parent_kind() != "type_parameter" {
                w.add_ref("type", w.text(node), node);
            }
        }
        "scoped_type_identifier" => {
            w.add_ref("type", &compact(w.text(node)), node);
            return Flow::Skip;
        }
        _ => {}
    }
    Flow::Descend
}

/// `client`, `this`, `a.b`: a receiver that can be written as a dotted name.
fn is_plain_chain(node: Node<'_>) -> bool {
    let mut cur = node;
    for _ in 0..3 {
        match cur.kind() {
            "identifier" | "this" | "super" => return true,
            "field_access" => match cur.child_by_field_name("object") {
                Some(object) => cur = object,
                None => return false,
            },
            _ => return false,
        }
    }
    false
}

/// The class a `new` expression names, without type arguments.
fn type_name(w: &Walker<'_, '_>, mut node: Node<'_>) -> Option<String> {
    for _ in 0..4 {
        match node.kind() {
            "type_identifier" => return Some(w.text(node).to_string()),
            "scoped_type_identifier" => return Some(compact(w.text(node))),
            "generic_type" => node = node.named_child(0)?,
            _ => return None,
        }
    }
    None
}

/// Spring mapping annotations in a declaration's modifiers: path, method and the literal.
fn mappings<'a, 't>(
    w: &Walker<'a, '_>,
    node: Node<'t>,
) -> Vec<(String, Option<&'static str>, Node<'t>)> {
    let mut found = Vec::new();
    let Some(modifiers) = named_children(node)
        .into_iter()
        .find(|n| n.kind() == "modifiers")
    else {
        return found;
    };
    for annotation in named_children(modifiers) {
        if annotation.kind() != "annotation" {
            continue;
        }
        let name = field_text(w, annotation, "name");
        let mut method = match name {
            "RequestMapping" => None,
            _ => match name.strip_suffix("Mapping").and_then(http_method) {
                Some(method) => Some(method),
                None => continue,
            },
        };
        let Some(arguments) = annotation.child_by_field_name("arguments") else {
            continue;
        };
        let mut path: Option<(String, Node<'t>)> = None;
        for argument in named_children(arguments) {
            match argument.kind() {
                "string_literal" => {
                    if let Some(text) = string_literal(w, argument) {
                        path = Some((text, argument));
                    }
                }
                "element_value_pair" => {
                    let key = field_text(w, argument, "key");
                    let Some(value) = argument.child_by_field_name("value") else {
                        continue;
                    };
                    if matches!(key, "value" | "path") {
                        if let Some(text) = string_literal(w, value) {
                            path = Some((text, value));
                        }
                    } else if key == "method" {
                        // RequestMethod.GET
                        let text = w.text(value);
                        method = http_method(text.rsplit('.').next().unwrap_or(text)).or(method);
                    }
                }
                _ => {}
            }
        }
        if let Some((path, literal)) = path {
            found.push((path, method, literal));
        }
    }
    found
}
