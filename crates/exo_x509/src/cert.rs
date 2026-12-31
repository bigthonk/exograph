//! Parsing a certificate (RFC 5280, section 4.1) into what server authentication needs.

use crate::X509Error;
use crate::oids;
use crate::sig::{SignatureAlgorithm, parse_algorithm};
use exo_der::{Reader, Tlv, tag};

/// The most names a subjectAltName may hold here; more is refused, to bound the work a
/// hostile certificate can cause.
const MAX_NAMES: usize = 1024;

/// The most extensions a certificate may have here.
const MAX_EXTENSIONS: usize = 64;

/// A subject public key.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PublicKeyInfo<'a> {
    /// RSA: the modulus and exponent, big-endian.
    Rsa { n: &'a [u8], e: &'a [u8] },
    /// ECDSA: the curve and the SEC 1 point as encoded.
    Ec {
        curve: exo_ecdsa::Curve,
        point: &'a [u8],
    },
    /// Any other key (DSA, Ed25519, another curve): such a certificate can be parsed, as
    /// some roots in a system store are, but nothing verifies under its key.
    Unsupported,
}

/// The basicConstraints extension.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BasicConstraints {
    pub ca: bool,
    pub path_len: Option<u64>,
}

/// One subjectAltName entry.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum GeneralName<'a> {
    /// dNSName, as its IA5String bytes.
    Dns(&'a [u8]),
    /// iPAddress: 4 or 16 bytes.
    Ip(&'a [u8]),
    /// Any other form, which server authentication does not use.
    Other,
}

/// A parsed certificate. Slices point into the DER it was parsed from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Certificate<'a> {
    /// The whole certificate.
    pub der: &'a [u8],
    /// The TBSCertificate, as signed.
    pub tbs: &'a [u8],
    /// None for an algorithm outside the supported list (SHA-1, for one). Such a
    /// certificate parses, since the self-signature of a root is never checked, but
    /// nothing it signs can be verified.
    pub signature_algorithm: Option<SignatureAlgorithm>,
    /// The signature's bytes (the BIT STRING's contents after the unused-bits byte).
    pub signature: &'a [u8],
    /// 1, 2 or 3.
    pub version: u8,
    /// The issuer and subject Names, as whole DER values (compared byte for byte).
    pub issuer: &'a [u8],
    pub subject: &'a [u8],
    /// Seconds since 1970.
    pub not_before: i64,
    pub not_after: i64,
    pub public_key: PublicKeyInfo<'a>,
    pub basic_constraints: Option<BasicConstraints>,
    /// keyUsage as two bytes, big-endian in BIT STRING order: digitalSignature is
    /// 0x8000, keyCertSign 0x0400.
    pub key_usage: Option<u16>,
    /// extKeyUsage's purposes (OID contents).
    pub ext_key_usage: Option<Vec<&'a [u8]>>,
    pub subject_alt_names: Option<Vec<GeneralName<'a>>>,
    /// The certificate has a nameConstraints extension. `exo_trust` refuses such a CA:
    /// it does not process the constraints, and ignoring them would accept too much.
    pub has_name_constraints: bool,
}

/// keyUsage digitalSignature.
pub const KEY_USAGE_DIGITAL_SIGNATURE: u16 = 0x8000;
/// keyUsage keyCertSign.
pub const KEY_USAGE_KEY_CERT_SIGN: u16 = 0x0400;

impl Certificate<'_> {
    /// True unless an extKeyUsage extension leaves out both serverAuth and
    /// anyExtendedKeyUsage (RFC 5280, section 4.2.1.12; anyExtendedKeyUsage is taken to
    /// allow every purpose, as Go's crypto/x509 does).
    pub fn allows_server_auth(&self) -> bool {
        match &self.ext_key_usage {
            None => true,
            Some(purposes) => purposes
                .iter()
                .any(|p| *p == oids::SERVER_AUTH || *p == oids::ANY_EXT_KEY_USAGE),
        }
    }

    /// True unless a keyUsage extension leaves out `bit` (one of the `KEY_USAGE_*`).
    pub fn allows_key_usage(&self, bit: u16) -> bool {
        match self.key_usage {
            None => true,
            Some(k) => k & bit == bit,
        }
    }
}

fn public_key(spki: &[u8]) -> Result<PublicKeyInfo<'_>, X509Error> {
    let mut r = Reader::new(spki);
    let mut alg = Reader::new(r.expect(tag::SEQUENCE)?);
    let key_bits = exo_der::bit_string_bytes(r.expect(tag::BIT_STRING)?)?;
    r.finish()?;
    let alg_oid = exo_der::oid(alg.expect(tag::OID)?)?;
    if alg_oid == oids::RSA_ENCRYPTION {
        if !alg.expect(tag::NULL)?.is_empty() {
            return Err(X509Error::Malformed);
        }
        alg.finish()?;
        let mut key = Reader::new(key_bits);
        let mut seq = Reader::new(key.expect(tag::SEQUENCE)?);
        key.finish()?;
        let n = exo_der::unsigned_integer(seq.expect(tag::INTEGER)?)?;
        let e = exo_der::unsigned_integer(seq.expect(tag::INTEGER)?)?;
        seq.finish()?;
        return Ok(PublicKeyInfo::Rsa { n, e });
    }
    if alg_oid == oids::EC_PUBLIC_KEY {
        // Only a named curve; explicit parameters are refused (RFC 5480, section 2.1.1).
        let curve_oid = match alg.optional(tag::OID)? {
            Some(t) => exo_der::oid(t.value)?,
            None => return Ok(PublicKeyInfo::Unsupported),
        };
        alg.finish()?;
        let curve = if curve_oid == oids::P256 {
            exo_ecdsa::Curve::P256
        } else if curve_oid == oids::P384 {
            exo_ecdsa::Curve::P384
        } else {
            return Ok(PublicKeyInfo::Unsupported);
        };
        return Ok(PublicKeyInfo::Ec {
            curve,
            point: key_bits,
        });
    }
    Ok(PublicKeyInfo::Unsupported)
}

fn basic_constraints(value: &[u8]) -> Result<BasicConstraints, X509Error> {
    let mut outer = Reader::new(value);
    let mut r = Reader::new(outer.expect(tag::SEQUENCE)?);
    outer.finish()?;
    let ca = match r.optional(tag::BOOLEAN)? {
        Some(t) => exo_der::boolean(t.value)?,
        None => false,
    };
    let path_len = match r.optional(tag::INTEGER)? {
        Some(t) => Some(exo_der::small_unsigned(t.value)?),
        None => None,
    };
    r.finish()?;
    Ok(BasicConstraints { ca, path_len })
}

fn key_usage(value: &[u8]) -> Result<u16, X509Error> {
    let mut r = Reader::new(value);
    let bits = exo_der::bit_string_flags(r.expect(tag::BIT_STRING)?)?;
    r.finish()?;
    // Nine flags are defined; a value of more than two bytes is refused.
    match bits {
        [] => Ok(0),
        [a] => Ok((*a as u16) << 8),
        [a, b] => Ok(((*a as u16) << 8) | *b as u16),
        _ => Err(X509Error::Malformed),
    }
}

fn ext_key_usage(value: &[u8]) -> Result<Vec<&[u8]>, X509Error> {
    let mut outer = Reader::new(value);
    let mut r = Reader::new(outer.expect(tag::SEQUENCE)?);
    outer.finish()?;
    let mut out = Vec::new();
    while !r.is_empty() {
        if out.len() >= MAX_NAMES {
            return Err(X509Error::Malformed);
        }
        out.push(exo_der::oid(r.expect(tag::OID)?)?);
    }
    if out.is_empty() {
        return Err(X509Error::Malformed); // SIZE (1..MAX)
    }
    Ok(out)
}

fn subject_alt_names(value: &[u8]) -> Result<Vec<GeneralName<'_>>, X509Error> {
    let mut outer = Reader::new(value);
    let mut r = Reader::new(outer.expect(tag::SEQUENCE)?);
    outer.finish()?;
    let mut out = Vec::new();
    while !r.is_empty() {
        if out.len() >= MAX_NAMES {
            return Err(X509Error::Malformed);
        }
        let t: Tlv = r.read()?;
        let name = if t.tag == tag::context_primitive(2) {
            GeneralName::Dns(t.value)
        } else if t.tag == tag::context_primitive(7) {
            if t.value.len() != 4 && t.value.len() != 16 {
                return Err(X509Error::Malformed);
            }
            GeneralName::Ip(t.value)
        } else {
            GeneralName::Other
        };
        out.push(name);
    }
    if out.is_empty() {
        return Err(X509Error::Malformed); // SIZE (1..MAX)
    }
    Ok(out)
}

/// What the extensions give.
#[derive(Default)]
struct Extensions<'a> {
    basic_constraints: Option<BasicConstraints>,
    key_usage: Option<u16>,
    ext_key_usage: Option<Vec<&'a [u8]>>,
    subject_alt_names: Option<Vec<GeneralName<'a>>>,
    has_name_constraints: bool,
}

fn extensions(value: &[u8]) -> Result<Extensions<'_>, X509Error> {
    let mut outer = Reader::new(value);
    let mut list = Reader::new(outer.expect(tag::SEQUENCE)?);
    outer.finish()?;
    let mut out = Extensions::default();
    let mut seen: Vec<&[u8]> = Vec::new();
    while !list.is_empty() {
        if seen.len() >= MAX_EXTENSIONS {
            return Err(X509Error::Malformed);
        }
        let mut ext = Reader::new(list.expect(tag::SEQUENCE)?);
        let id = exo_der::oid(ext.expect(tag::OID)?)?;
        let critical = match ext.optional(tag::BOOLEAN)? {
            Some(t) => exo_der::boolean(t.value)?,
            None => false,
        };
        let body = ext.expect(tag::OCTET_STRING)?;
        ext.finish()?;
        for earlier in &seen {
            if *earlier == id {
                return Err(X509Error::DuplicateExtension);
            }
        }
        seen.push(id);
        if id == oids::BASIC_CONSTRAINTS {
            out.basic_constraints = Some(basic_constraints(body)?);
        } else if id == oids::KEY_USAGE {
            out.key_usage = Some(key_usage(body)?);
        } else if id == oids::EXT_KEY_USAGE {
            out.ext_key_usage = Some(ext_key_usage(body)?);
        } else if id == oids::SUBJECT_ALT_NAME {
            out.subject_alt_names = Some(subject_alt_names(body)?);
        } else if id == oids::NAME_CONSTRAINTS {
            out.has_name_constraints = true;
        } else if critical {
            return Err(X509Error::UnknownCriticalExtension);
        }
    }
    if seen.is_empty() {
        return Err(X509Error::Malformed); // SIZE (1..MAX)
    }
    Ok(out)
}

/// Parses one certificate. The whole input must be the certificate.
pub fn parse(der: &[u8]) -> Result<Certificate<'_>, X509Error> {
    let mut top = Reader::new(der);
    let cert = top.read()?;
    top.finish()?;
    if cert.tag != tag::SEQUENCE {
        return Err(X509Error::Malformed);
    }
    let mut c = Reader::new(cert.value);
    let tbs = c.read()?;
    if tbs.tag != tag::SEQUENCE {
        return Err(X509Error::Malformed);
    }
    let outer_alg = c.read()?;
    if outer_alg.tag != tag::SEQUENCE {
        return Err(X509Error::Malformed);
    }
    let signature = exo_der::bit_string_bytes(c.expect(tag::BIT_STRING)?)?;
    c.finish()?;

    let mut t = Reader::new(tbs.value);
    let version = match t.optional(tag::context_constructed(0))? {
        Some(v) => {
            let mut vr = Reader::new(v.value);
            let n = exo_der::small_unsigned(vr.expect(tag::INTEGER)?)?;
            vr.finish()?;
            match n {
                0 => 1,
                1 => 2,
                2 => 3,
                _ => return Err(X509Error::Malformed),
            }
        }
        None => 1,
    };
    // The serial must be a DER INTEGER: not empty, and without a needless leading 00 or
    // FF. RFC 5280 also asks for a positive one of at most 20 bytes, but CAs have issued
    // negative and longer ones, and nothing here uses the serial, so those are read.
    let serial = t.expect(tag::INTEGER)?;
    let padded = serial.len() > 1
        && ((serial[0] == 0x00 && serial[1] & 0x80 == 0)
            || (serial[0] == 0xff && serial[1] & 0x80 != 0));
    if serial.is_empty() || padded {
        return Err(X509Error::Malformed);
    }
    let inner_alg = t.read()?;
    // The algorithm inside the signed part must be the one outside (RFC 5280, 4.1.1.2).
    if inner_alg.raw != outer_alg.raw {
        return Err(X509Error::Malformed);
    }
    let signature_algorithm = match parse_algorithm(outer_alg.value) {
        Ok(alg) => Some(alg),
        Err(X509Error::Unsupported) => None,
        Err(e) => return Err(e),
    };
    let issuer = t.read()?;
    if issuer.tag != tag::SEQUENCE {
        return Err(X509Error::Malformed);
    }
    let mut validity = Reader::new(t.expect(tag::SEQUENCE)?);
    let nb = validity.read()?;
    let na = validity.read()?;
    validity.finish()?;
    let not_before = exo_der::time(nb.tag, nb.value)?;
    let not_after = exo_der::time(na.tag, na.value)?;
    let subject = t.read()?;
    if subject.tag != tag::SEQUENCE {
        return Err(X509Error::Malformed);
    }
    let public_key = public_key(t.expect(tag::SEQUENCE)?)?;
    // issuerUniqueID and subjectUniqueID are read past; nothing uses them.
    let _ = t.optional(tag::context_primitive(1))?;
    let _ = t.optional(tag::context_primitive(2))?;
    let ext = match t.optional(tag::context_constructed(3))? {
        Some(e) if version == 3 => extensions(e.value)?,
        Some(_) => return Err(X509Error::Malformed),
        None => Extensions::default(),
    };
    t.finish()?;

    Ok(Certificate {
        der,
        tbs: tbs.raw,
        signature_algorithm,
        signature,
        version,
        issuer: issuer.raw,
        subject: subject.raw,
        not_before,
        not_after,
        public_key,
        basic_constraints: ext.basic_constraints,
        key_usage: ext.key_usage,
        ext_key_usage: ext.ext_key_usage,
        subject_alt_names: ext.subject_alt_names,
        has_name_constraints: ext.has_name_constraints,
    })
}
