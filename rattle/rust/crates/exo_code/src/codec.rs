//! A [`Record`] as bytes and back: the per-content facts cache. Pure; `decode_record`
//! checks everything it reads and never panics, whatever the bytes.
//!
//! ```text
//! header (32 bytes, little-endian)
//!   0  magic        8 bytes  "EXOFACT\n"
//!   8  version      u32      FORMAT_VERSION
//!  12  rules        u32      RULES_VERSION: what decides the rows
//!  16  payload_len  u64      bytes after the header; the file is exactly header + payload
//!  24  checksum     u64      FNV-1a 64 of the payload
//! payload
//!   key      str            the content's id as the caller spells it (hex), at most 64 bytes
//!   size, lines             varint each
//!   class, shebang, lang, manifest, parse, manifest_read, reading   one byte each
//!   syms     dense: u8, count: varint, then per row:
//!            [local_id] parent+1 kind name qname start_line end_line start_byte end_byte
//!            signature? doc_start? doc_end?
//!   refs     dense, count, then: [local_id] kind name enclosing+1 line start_byte end_byte
//!   deps     dense, count, then: [local_id] ecosystem role package version? scope? line?
//!   apis     dense, count, then: [local_id] kind role name method? source sym+1 line?
//! ```
//!
//! `varint` is LEB128 in its shortest form; `str` is a varint length and UTF-8 bytes;
//! `x?` is a byte 0 or 1 and then the value; `x+1` is a varint, 0 for none. A kind is
//! one byte (its place in the reference's list), or 255 and a `str` for any other text.
//! `dense` is 1 when every row's `local_id` is its position (then no row writes it),
//! which is what the extractor gives. The encoding is canonical: bytes that decode
//! encode to themselves.

use exo_graph::{ApiFact, DepFact, RefFact, SymFact};

use crate::detect::{Lang, ManifestKind, READS_DEV_REQUIREMENTS};
use crate::record::{BlobMeta, Parse, Record, TextClass};

pub const FORMAT_VERSION: u32 = 2;

/// The version of what decides a record's rows: `exo_syntax`'s scanners and manifest
/// readers, the detection rules and the classification here. **Raise it whenever any
/// of them changes what a content gives**; records of another version are not read.
pub const RULES_VERSION: u32 = 6;

const MAGIC: [u8; 8] = *b"EXOFACT\n";
const HEADER_LEN: usize = 32;
const MAX_KEY_BYTES: usize = 64;
const OTHER_KIND: u8 = 255;

const SYM_KINDS: [&str; 13] = [
    "function",
    "method",
    "class",
    "struct",
    "enum",
    "interface",
    "trait",
    "module",
    "type",
    "const",
    "var",
    "field",
    "macro",
];
const REF_KINDS: [&str; 5] = ["call", "client_url", "import", "route", "type"];

/// Why bytes are not a record.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CacheError {
    /// Shorter than its header, or not the length its header states.
    Length,
    Magic,
    /// Another format version.
    Version,
    /// Written under other extraction rules ([`RULES_VERSION`]).
    Rules,
    Checksum,
    /// The payload ends inside a value, or has bytes left over.
    Truncated,
    /// A value that the format does not allow: a number too large or not in its
    /// shortest form, a code out of range, text that is not UTF-8.
    Value,
}

fn fnv1a(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

fn put_varint(out: &mut Vec<u8>, mut value: u64) {
    while value >= 0x80 {
        out.push((value & 0x7f) as u8 | 0x80);
        value >>= 7;
    }
    out.push(value as u8);
}

fn put_str(out: &mut Vec<u8>, text: &str) {
    put_varint(out, text.len() as u64);
    out.extend_from_slice(text.as_bytes());
}

fn put_opt_str(out: &mut Vec<u8>, text: &Option<String>) {
    match text {
        Some(text) => {
            out.push(1);
            put_str(out, text);
        }
        None => out.push(0),
    }
}

fn put_opt_u32(out: &mut Vec<u8>, value: Option<u32>) {
    match value {
        Some(value) => {
            out.push(1);
            put_varint(out, value as u64);
        }
        None => out.push(0),
    }
}

/// 0 for none, else the value plus one.
fn put_link(out: &mut Vec<u8>, value: Option<u32>) {
    match value {
        Some(value) => put_varint(out, value as u64 + 1),
        None => out.push(0),
    }
}

fn put_kind(out: &mut Vec<u8>, kinds: &[&str], kind: &str) {
    let mut i = 0;
    while i < kinds.len() {
        if kinds[i] == kind {
            out.push(i as u8);
            return;
        }
        i += 1;
    }
    out.push(OTHER_KIND);
    put_str(out, kind);
}

fn class_code(class: TextClass) -> u8 {
    match class {
        TextClass::Text => 0,
        TextClass::Oversize => 1,
        TextClass::Binary => 2,
        TextClass::NotUtf8 => 3,
        TextClass::Unreadable => 4,
    }
}

fn parse_code(parse: Parse) -> u8 {
    match parse {
        Parse::None => 0,
        Parse::Ok => 1,
        Parse::Partial => 2,
        Parse::Unsupported => 3,
        Parse::FailedTooLarge => 4,
        Parse::FailedNesting => 5,
        Parse::FailedLongLines => 6,
        Parse::FailedNotUtf8 => 7,
    }
}

fn lang_code(lang: Option<Lang>) -> u8 {
    match lang {
        Some(lang) => lang.code(),
        None => 0,
    }
}

fn manifest_code(kind: Option<ManifestKind>) -> u8 {
    match kind {
        Some(kind) => kind.code(),
        None => 0,
    }
}

fn syms_dense(syms: &[SymFact]) -> bool {
    let mut i = 0;
    while i < syms.len() {
        if syms[i].local_id as usize != i {
            return false;
        }
        i += 1;
    }
    true
}

fn refs_dense(refs: &[RefFact]) -> bool {
    let mut i = 0;
    while i < refs.len() {
        if refs[i].local_id as usize != i {
            return false;
        }
        i += 1;
    }
    true
}

fn deps_dense(deps: &[DepFact]) -> bool {
    let mut i = 0;
    while i < deps.len() {
        if deps[i].local_id as usize != i {
            return false;
        }
        i += 1;
    }
    true
}

fn apis_dense(apis: &[ApiFact]) -> bool {
    let mut i = 0;
    while i < apis.len() {
        if apis[i].local_id as usize != i {
            return false;
        }
        i += 1;
    }
    true
}

fn put_apis(out: &mut Vec<u8>, apis: &[ApiFact]) {
    let dense = apis_dense(apis);
    out.push(dense as u8);
    put_varint(out, apis.len() as u64);
    for api in apis {
        if !dense {
            put_varint(out, api.local_id as u64);
        }
        put_str(out, &api.kind);
        put_str(out, &api.role);
        put_str(out, &api.name);
        put_opt_str(out, &api.method);
        put_str(out, &api.source);
        put_link(out, api.sym);
        put_opt_u32(out, api.line);
    }
}

fn put_syms(out: &mut Vec<u8>, syms: &[SymFact]) {
    let dense = syms_dense(syms);
    out.push(dense as u8);
    put_varint(out, syms.len() as u64);
    for sym in syms {
        if !dense {
            put_varint(out, sym.local_id as u64);
        }
        put_link(out, sym.parent);
        put_kind(out, &SYM_KINDS, &sym.kind);
        put_str(out, &sym.name);
        put_str(out, &sym.qname);
        put_varint(out, sym.start_line as u64);
        put_varint(out, sym.end_line as u64);
        put_varint(out, sym.start_byte as u64);
        put_varint(out, sym.end_byte as u64);
        put_opt_str(out, &sym.signature);
        put_opt_u32(out, sym.doc_start);
        put_opt_u32(out, sym.doc_end);
    }
}

fn put_refs(out: &mut Vec<u8>, refs: &[RefFact]) {
    let dense = refs_dense(refs);
    out.push(dense as u8);
    put_varint(out, refs.len() as u64);
    for reference in refs {
        if !dense {
            put_varint(out, reference.local_id as u64);
        }
        put_kind(out, &REF_KINDS, &reference.kind);
        put_str(out, &reference.name);
        put_link(out, reference.enclosing);
        put_varint(out, reference.line as u64);
        put_varint(out, reference.start_byte as u64);
        put_varint(out, reference.end_byte as u64);
    }
}

fn put_deps(out: &mut Vec<u8>, deps: &[DepFact]) {
    let dense = deps_dense(deps);
    out.push(dense as u8);
    put_varint(out, deps.len() as u64);
    for dep in deps {
        if !dense {
            put_varint(out, dep.local_id as u64);
        }
        put_str(out, &dep.ecosystem);
        put_str(out, &dep.role);
        put_str(out, &dep.package);
        put_opt_str(out, &dep.version);
        put_opt_str(out, &dep.scope);
        put_opt_u32(out, dep.line);
    }
}

/// The bytes of `record`, stored under `key` (the content's id as text; at most 64
/// bytes are kept, which holds a SHA-256 in hex).
pub fn encode_record(key: &str, record: &Record) -> Vec<u8> {
    let mut payload: Vec<u8> = Vec::new();
    let key = if key.len() <= MAX_KEY_BYTES && key.is_ascii() {
        key
    } else {
        ""
    };
    put_str(&mut payload, key);
    let meta = &record.meta;
    put_varint(&mut payload, meta.size);
    put_varint(&mut payload, meta.lines);
    payload.push(class_code(meta.class));
    payload.push(lang_code(meta.shebang));
    payload.push(lang_code(meta.lang));
    payload.push(manifest_code(meta.manifest));
    payload.push(parse_code(meta.parse));
    payload.push(meta.manifest_read as u8);
    payload.push(meta.reading);
    put_syms(&mut payload, &record.syms);
    put_refs(&mut payload, &record.refs);
    put_deps(&mut payload, &record.deps);
    put_apis(&mut payload, &record.apis);

    let mut out: Vec<u8> = Vec::with_capacity(HEADER_LEN + payload.len());
    out.extend_from_slice(&MAGIC);
    out.extend_from_slice(&FORMAT_VERSION.to_le_bytes());
    out.extend_from_slice(&RULES_VERSION.to_le_bytes());
    out.extend_from_slice(&(payload.len() as u64).to_le_bytes());
    out.extend_from_slice(&fnv1a(&payload).to_le_bytes());
    out.extend_from_slice(&payload);
    out
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn byte(&mut self) -> Result<u8, CacheError> {
        match self.bytes.get(self.at) {
            Some(byte) => {
                self.at += 1;
                Ok(*byte)
            }
            None => Err(CacheError::Truncated),
        }
    }

    fn varint(&mut self) -> Result<u64, CacheError> {
        let mut value: u64 = 0;
        let mut shift: u32 = 0;
        loop {
            let byte = self.byte()?;
            let bits = (byte & 0x7f) as u64;
            // The tenth byte holds bit 63 alone.
            if shift == 63 && bits > 1 {
                return Err(CacheError::Value);
            }
            value |= bits << shift;
            if byte & 0x80 == 0 {
                // Shortest form: no final zero byte but for the number 0 itself.
                if byte == 0 && shift > 0 {
                    return Err(CacheError::Value);
                }
                return Ok(value);
            }
            if shift == 63 {
                return Err(CacheError::Value);
            }
            shift += 7;
        }
    }

    fn u32(&mut self) -> Result<u32, CacheError> {
        match u32::try_from(self.varint()?) {
            Ok(value) => Ok(value),
            Err(_) => Err(CacheError::Value),
        }
    }

    fn flag(&mut self) -> Result<bool, CacheError> {
        match self.byte()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(CacheError::Value),
        }
    }

    fn text(&mut self) -> Result<String, CacheError> {
        let len = self.varint()?;
        let left = (self.bytes.len() - self.at) as u64;
        if len > left {
            return Err(CacheError::Truncated);
        }
        let end = self.at + len as usize;
        let Some(raw) = self.bytes.get(self.at..end) else {
            return Err(CacheError::Truncated);
        };
        self.at = end;
        match core::str::from_utf8(raw) {
            Ok(text) => Ok(String::from(text)),
            Err(_) => Err(CacheError::Value),
        }
    }

    fn opt_text(&mut self) -> Result<Option<String>, CacheError> {
        if self.flag()? {
            Ok(Some(self.text()?))
        } else {
            Ok(None)
        }
    }

    fn opt_u32(&mut self) -> Result<Option<u32>, CacheError> {
        if self.flag()? {
            Ok(Some(self.u32()?))
        } else {
            Ok(None)
        }
    }

    fn link(&mut self) -> Result<Option<u32>, CacheError> {
        let value = self.varint()?;
        if value == 0 {
            return Ok(None);
        }
        match u32::try_from(value - 1) {
            Ok(value) => Ok(Some(value)),
            Err(_) => Err(CacheError::Value),
        }
    }

    fn kind(&mut self, kinds: &[&str]) -> Result<String, CacheError> {
        let code = self.byte()?;
        if code == OTHER_KIND {
            let text = self.text()?;
            // Canonical: a listed kind is written as its code.
            let mut i = 0;
            while i < kinds.len() {
                if kinds[i] == text {
                    return Err(CacheError::Value);
                }
                i += 1;
            }
            return Ok(text);
        }
        match kinds.get(code as usize) {
            Some(kind) => Ok(String::from(*kind)),
            None => Err(CacheError::Value),
        }
    }

    /// A row's `local_id`: its position when the list is dense, else read.
    fn local_id(&mut self, dense: bool, position: u64) -> Result<u32, CacheError> {
        if dense {
            match u32::try_from(position) {
                Ok(id) => Ok(id),
                Err(_) => Err(CacheError::Value),
            }
        } else {
            self.u32()
        }
    }

    fn lang(&mut self) -> Result<Option<Lang>, CacheError> {
        let code = self.byte()?;
        if code == 0 {
            return Ok(None);
        }
        match Lang::from_code(code) {
            Some(lang) => Ok(Some(lang)),
            None => Err(CacheError::Value),
        }
    }

    fn manifest(&mut self) -> Result<Option<ManifestKind>, CacheError> {
        let code = self.byte()?;
        if code == 0 {
            return Ok(None);
        }
        match ManifestKind::from_code(code) {
            Some(kind) => Ok(Some(kind)),
            None => Err(CacheError::Value),
        }
    }

    fn class(&mut self) -> Result<TextClass, CacheError> {
        match self.byte()? {
            0 => Ok(TextClass::Text),
            1 => Ok(TextClass::Oversize),
            2 => Ok(TextClass::Binary),
            3 => Ok(TextClass::NotUtf8),
            4 => Ok(TextClass::Unreadable),
            _ => Err(CacheError::Value),
        }
    }

    fn parse(&mut self) -> Result<Parse, CacheError> {
        match self.byte()? {
            0 => Ok(Parse::None),
            1 => Ok(Parse::Ok),
            2 => Ok(Parse::Partial),
            3 => Ok(Parse::Unsupported),
            4 => Ok(Parse::FailedTooLarge),
            5 => Ok(Parse::FailedNesting),
            6 => Ok(Parse::FailedLongLines),
            7 => Ok(Parse::FailedNotUtf8),
            _ => Err(CacheError::Value),
        }
    }

    // Each list is read row by row without reserving for its stated count: a row
    // takes at least one byte, so a false count ends at the end of the payload.

    fn syms(&mut self) -> Result<Vec<SymFact>, CacheError> {
        let dense = self.flag()?;
        let count = self.varint()?;
        let mut syms: Vec<SymFact> = Vec::new();
        let mut i: u64 = 0;
        while i < count {
            let local_id = self.local_id(dense, i)?;
            let parent = self.link()?;
            let kind = self.kind(&SYM_KINDS)?;
            let name = self.text()?;
            let qname = self.text()?;
            let start_line = self.u32()?;
            let end_line = self.u32()?;
            let start_byte = self.u32()?;
            let end_byte = self.u32()?;
            let signature = self.opt_text()?;
            let doc_start = self.opt_u32()?;
            let doc_end = self.opt_u32()?;
            syms.push(SymFact {
                local_id,
                parent,
                kind,
                name,
                qname,
                start_line,
                end_line,
                start_byte,
                end_byte,
                signature,
                doc_start,
                doc_end,
            });
            i += 1;
        }
        if !dense && syms_dense(&syms) {
            return Err(CacheError::Value);
        }
        Ok(syms)
    }

    fn refs(&mut self) -> Result<Vec<RefFact>, CacheError> {
        let dense = self.flag()?;
        let count = self.varint()?;
        let mut refs: Vec<RefFact> = Vec::new();
        let mut i: u64 = 0;
        while i < count {
            let local_id = self.local_id(dense, i)?;
            let kind = self.kind(&REF_KINDS)?;
            let name = self.text()?;
            let enclosing = self.link()?;
            let line = self.u32()?;
            let start_byte = self.u32()?;
            let end_byte = self.u32()?;
            refs.push(RefFact {
                local_id,
                kind,
                name,
                enclosing,
                line,
                start_byte,
                end_byte,
            });
            i += 1;
        }
        if !dense && refs_dense(&refs) {
            return Err(CacheError::Value);
        }
        Ok(refs)
    }

    fn deps(&mut self) -> Result<Vec<DepFact>, CacheError> {
        let dense = self.flag()?;
        let count = self.varint()?;
        let mut deps: Vec<DepFact> = Vec::new();
        let mut i: u64 = 0;
        while i < count {
            let local_id = self.local_id(dense, i)?;
            let ecosystem = self.text()?;
            let role = self.text()?;
            let package = self.text()?;
            let version = self.opt_text()?;
            let scope = self.opt_text()?;
            let line = self.opt_u32()?;
            deps.push(DepFact {
                local_id,
                ecosystem,
                role,
                package,
                version,
                scope,
                line,
            });
            i += 1;
        }
        if !dense && deps_dense(&deps) {
            return Err(CacheError::Value);
        }
        Ok(deps)
    }

    fn apis(&mut self) -> Result<Vec<ApiFact>, CacheError> {
        let dense = self.flag()?;
        let count = self.varint()?;
        let mut apis: Vec<ApiFact> = Vec::new();
        let mut i: u64 = 0;
        while i < count {
            let local_id = self.local_id(dense, i)?;
            let kind = self.text()?;
            let role = self.text()?;
            let name = self.text()?;
            let method = self.opt_text()?;
            let source = self.text()?;
            let sym = self.link()?;
            let line = self.opt_u32()?;
            apis.push(ApiFact {
                local_id,
                kind,
                role,
                name,
                method,
                source,
                sym,
                line,
            });
            i += 1;
        }
        if !dense && apis_dense(&apis) {
            return Err(CacheError::Value);
        }
        Ok(apis)
    }
}

fn le_u32(bytes: &[u8], at: usize) -> Option<u32> {
    let raw = bytes.get(at..at + 4)?;
    let mut word = [0u8; 4];
    let mut i = 0;
    while i < 4 {
        word[i] = raw[i];
        i += 1;
    }
    Some(u32::from_le_bytes(word))
}

fn le_u64(bytes: &[u8], at: usize) -> Option<u64> {
    let raw = bytes.get(at..at + 8)?;
    let mut word = [0u8; 8];
    let mut i = 0;
    while i < 8 {
        word[i] = raw[i];
        i += 1;
    }
    Some(u64::from_le_bytes(word))
}

/// The key and the record that `bytes` hold, or why they hold none. The caller
/// compares the key with the id it asked for.
pub fn decode_record(bytes: &[u8]) -> Result<(String, Record), CacheError> {
    if bytes.len() < HEADER_LEN {
        return Err(CacheError::Length);
    }
    if bytes.get(..8) != Some(&MAGIC[..]) {
        return Err(CacheError::Magic);
    }
    if le_u32(bytes, 8) != Some(FORMAT_VERSION) {
        return Err(CacheError::Version);
    }
    if le_u32(bytes, 12) != Some(RULES_VERSION) {
        return Err(CacheError::Rules);
    }
    let payload = match bytes.get(HEADER_LEN..) {
        Some(payload) => payload,
        None => return Err(CacheError::Length),
    };
    if le_u64(bytes, 16) != Some(payload.len() as u64) {
        return Err(CacheError::Length);
    }
    if le_u64(bytes, 24) != Some(fnv1a(payload)) {
        return Err(CacheError::Checksum);
    }
    let mut reader = Reader {
        bytes: payload,
        at: 0,
    };
    let key = reader.text()?;
    if key.len() > MAX_KEY_BYTES || !key.is_ascii() {
        return Err(CacheError::Value);
    }
    let size = reader.varint()?;
    let lines = reader.varint()?;
    let class = reader.class()?;
    let shebang = reader.lang()?;
    let lang = reader.lang()?;
    let manifest = reader.manifest()?;
    let parse = reader.parse()?;
    let manifest_read = reader.flag()?;
    let reading = reader.byte()?;
    if reading > READS_DEV_REQUIREMENTS {
        return Err(CacheError::Value);
    }
    let syms = reader.syms()?;
    let refs = reader.refs()?;
    let deps = reader.deps()?;
    let apis = reader.apis()?;
    if reader.at != payload.len() {
        return Err(CacheError::Truncated);
    }
    let meta = BlobMeta {
        size,
        lines,
        class,
        shebang,
        lang,
        manifest,
        parse,
        manifest_read,
        reading,
    };
    Ok((
        key,
        Record {
            meta,
            syms,
            refs,
            deps,
            apis,
        },
    ))
}
