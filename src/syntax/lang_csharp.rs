//! C#.
//!
//! A namespace is a `module` and the first part of the qualified names inside it; a
//! file-scoped namespace covers the rest of the file. Properties are `field`s. Import
//! references are `using` targets as written, `Target as Alias` for an alias.

use tree_sitter::Node;

use super::iface::is_client_call;
use super::walk::{Flow, Rules, ScopeKind, Walker, compact, named_children, string_literal};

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

fn enter<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, field: Option<&'t str>) -> Flow {
    match node.kind() {
        "namespace_declaration" => {
            let name = compact(field_text(w, node, "name"));
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, "module", &name, body, Some(ScopeKind::Module));
        }
        "file_scoped_namespace_declaration" => {
            let name = compact(field_text(w, node, "name"));
            if w.add_sym(node, node, "module", &name, None, Some(ScopeKind::Module))
                .is_some()
            {
                w.scope_covers_parent();
            }
        }
        "class_declaration" | "record_declaration" => type_decl(w, node, "class"),
        "struct_declaration" | "record_struct_declaration" => type_decl(w, node, "struct"),
        "interface_declaration" => type_decl(w, node, "interface"),
        "enum_declaration" => type_decl(w, node, "enum"),
        "enum_member_declaration" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "const", name, None, None);
        }
        "delegate_declaration" => {
            let name = field_text(w, node, "name");
            w.add_sym(node, node, "type", name, None, None);
        }
        "method_declaration" | "constructor_declaration" | "local_function_statement" => {
            let kind = if node.kind() == "local_function_statement" {
                "function"
            } else {
                "method"
            };
            let name = field_text(w, node, "name");
            let body = node.child_by_field_name("body");
            w.add_sym(node, node, kind, name, body, Some(ScopeKind::Func));
        }
        "property_declaration" if w.in_type() => {
            let name = field_text(w, node, "name");
            let end = node
                .child_by_field_name("name")
                .map(|n| n.end_byte())
                .unwrap_or(node.end_byte());
            w.add_sym_at(node, node.start_byte(), end, "field", name, None);
        }
        "variable_declarator"
            if w.in_type()
                && w.parent_kind() == "variable_declaration"
                && matches!(
                    w.grandparent_kind(),
                    "field_declaration" | "event_field_declaration"
                ) =>
        {
            let name = field_text(w, node, "name");
            if let Some(statement) = w.ancestor(2) {
                w.add_sym(statement, statement, "field", name, None, None);
            }
        }
        "using_directive" => {
            let alias = field_text(w, node, "name");
            let target = named_children(node)
                .into_iter()
                .rfind(|n| matches!(n.kind(), "identifier" | "qualified_name" | "generic_name"));
            if let Some(target) = target {
                let path = compact(w.text(target));
                // `using Alias = Target;` has the alias in the `name` field.
                if !alias.is_empty() && alias != path {
                    w.add_ref("import", &format!("{path} as {alias}"), node);
                } else {
                    w.add_ref("import", &path, node);
                }
            }
            return Flow::Skip;
        }
        "invocation_expression" => {
            let Some(function) = node.child_by_field_name("function") else {
                return Flow::Descend;
            };
            let (name, at) = match function.kind() {
                "identifier" => (w.text(function).to_string(), function),
                "generic_name" => match function.named_child(0) {
                    Some(name) => (w.text(name).to_string(), name),
                    None => return Flow::Descend,
                },
                "member_access_expression" => {
                    let Some(member) = function.child_by_field_name("name") else {
                        return Flow::Descend;
                    };
                    let member_name = match member.kind() {
                        "generic_name" => member.named_child(0).map(|n| w.text(n)).unwrap_or(""),
                        _ => w.text(member),
                    };
                    match function.child_by_field_name("expression") {
                        Some(expression) if is_plain_chain(expression) => (
                            format!("{}.{member_name}", compact(w.text(expression))),
                            function,
                        ),
                        // A method of whatever the expression gives: `.name`.
                        _ => (format!(".{member_name}"), member),
                    }
                }
                _ => return Flow::Descend,
            };
            w.add_ref("call", &name, at);
            if let Some(first) = node
                .child_by_field_name("arguments")
                .and_then(|a| a.named_child(0))
                .and_then(|a| a.named_child(0))
                && let Some(literal) = string_literal(w, first)
                && is_client_call(&name, &literal)
            {
                w.add_ref("client_url", &literal, first);
            }
        }
        "identifier" | "qualified_name" | "generic_name" => {
            let parent = w.parent_kind();
            let in_type_position = matches!(field, Some("type" | "returns"))
                || matches!(
                    parent,
                    "base_list" | "type_argument_list" | "nullable_type" | "array_type"
                );
            if !in_type_position {
                return Flow::Descend;
            }
            let (name, at) = match node.kind() {
                "generic_name" => match node.named_child(0) {
                    Some(name) => (w.text(name).to_string(), name),
                    None => return Flow::Descend,
                },
                _ => (compact(w.text(node)), node),
            };
            // `new Quote(1)` calls the constructor.
            let kind = if parent == "object_creation_expression" {
                "call"
            } else {
                "type"
            };
            if name != "var" {
                w.add_ref(kind, &name, at);
            }
            if node.kind() == "qualified_name" {
                return Flow::Skip;
            }
        }
        _ => {}
    }
    Flow::Descend
}

fn type_decl<'t>(w: &mut Walker<'_, 't>, node: Node<'t>, kind: &'static str) {
    let name = field_text(w, node, "name");
    let body = node.child_by_field_name("body");
    w.add_sym(node, node, kind, name, body, Some(ScopeKind::Type));
}

fn is_plain_chain(node: Node<'_>) -> bool {
    let mut cur = node;
    for _ in 0..3 {
        match cur.kind() {
            "identifier" | "this" | "base" | "this_expression" | "base_expression" => return true,
            "member_access_expression" => match cur.child_by_field_name("expression") {
                Some(expression) => cur = expression,
                None => return false,
            },
            _ => return false,
        }
    }
    false
}
