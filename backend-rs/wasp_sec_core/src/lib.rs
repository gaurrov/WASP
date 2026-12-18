use pyo3::prelude::*;
use sha2::{Digest, Sha256};

/// O(n) single-pass token-based PII & secret scrubber.
/// Redacts emails, API keys (AIza/gsk_/sk-), Indian PANs (AAAAA9999A),
/// and 10-12 digit phone/Aadhaar numbers without backtracking regex overhead.
pub fn scrub_pii_core(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut start = 0usize;
    let bytes = input.as_bytes();
    let len = bytes.len();

    while start < len {
        // Copy whitespace/punctuation separators verbatim
        if bytes[start].is_ascii_whitespace() || matches!(bytes[start], b',' | b';' | b'(' | b')' | b'[' | b']' | b'<' | b'>' | b'"' | b'\'') {
            out.push(bytes[start] as char);
            start += 1;
            continue;
        }
        let mut end = start;
        while end < len
            && !bytes[end].is_ascii_whitespace()
            && !matches!(bytes[end], b',' | b';' | b'(' | b')' | b'[' | b']' | b'<' | b'>' | b'"' | b'\'')
        {
            end += 1;
        }
        let token = &input[start..end];
        if is_secret_token(token) {
            out.push_str("[REDACTED_SECRET]");
        } else if is_email(token) {
            out.push_str("[REDACTED_EMAIL]");
        } else if is_pan(token) {
            out.push_str("[REDACTED_PAN]");
        } else if is_phone_or_aadhaar(token) {
            out.push_str("[REDACTED_ID]");
        } else {
            out.push_str(token);
        }
        start = end;
    }
    out
}

fn is_secret_token(t: &str) -> bool {
    (t.starts_with("AIza") || t.starts_with("gsk_") || t.starts_with("sk-")) && t.len() >= 16
}

fn is_email(t: &str) -> bool {
    if let Some(at) = t.find('@') {
        if at > 0 && at + 3 < t.len() {
            let domain = &t[at + 1..];
            return domain.contains('.') && !domain.starts_with('.') && !domain.ends_with('.');
        }
    }
    false
}

fn is_pan(t: &str) -> bool {
    let b = t.as_bytes();
    b.len() == 10
        && b[0..5].iter().all(|c| c.is_ascii_uppercase())
        && b[5..9].iter().all(|c| c.is_ascii_digit())
        && b[9].is_ascii_uppercase()
}

fn is_phone_or_aadhaar(t: &str) -> bool {
    let mut digits = 0usize;
    for ch in t.bytes() {
        if ch.is_ascii_digit() {
            digits += 1;
        } else if !matches!(ch, b'+' | b'-') {
            return false;
        }
    }
    (10..=12).contains(&digits)
}

pub fn sha256_hex_core(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hex::encode(hasher.finalize())
}

pub fn verify_magic_bytes_core(bytes: &[u8]) -> Option<&'static str> {
    if bytes.len() >= 5 && &bytes[..5] == b"%PDF-" {
        return Some("application/pdf");
    }
    if bytes.len() >= 8 && &bytes[..8] == b"\x89PNG\r\n\x1a\n" {
        return Some("image/png");
    }
    if bytes.len() >= 3 && &bytes[..3] == b"\xFF\xD8\xFF" {
        return Some("image/jpeg");
    }
    if bytes.len() >= 4 && (&bytes[..4] == b"II*\x00" || &bytes[..4] == b"MM\x00*") {
        return Some("image/tiff");
    }
    if bytes.len() >= 12 && &bytes[..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        return Some("image/webp");
    }
    None
}

#[pyfunction]
fn scrub_pii(text: &str) -> String {
    scrub_pii_core(text)
}

#[pyfunction]
fn sha256_hex(data: &[u8]) -> String {
    sha256_hex_core(data)
}

#[pyfunction]
fn verify_magic_bytes(data: &[u8]) -> Option<&'static str> {
    verify_magic_bytes_core(data)
}

#[pymodule]
fn wasp_sec_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(scrub_pii, m)?)?;
    m.add_function(wrap_pyfunction!(sha256_hex, m)?)?;
    m.add_function(wrap_pyfunction!(verify_magic_bytes, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scrubs_email_pan_phone_and_api_keys() {
        let raw = "Contact dean@college.edu, PAN ABCDE1234F, phone +91-9876543210, key AIzaSyD1234567890abcdef";
        let scrubbed = scrub_pii_core(raw);
        assert!(scrubbed.contains("[REDACTED_EMAIL]"));
        assert!(scrubbed.contains("[REDACTED_PAN]"));
        assert!(scrubbed.contains("[REDACTED_ID]"));
        assert!(scrubbed.contains("[REDACTED_SECRET]"));
        assert!(!scrubbed.contains("dean@college.edu"));
        assert!(!scrubbed.contains("ABCDE1234F"));
    }

    #[test]
    fn hashes_and_sniffs_magic_bytes() {
        assert_eq!(sha256_hex_core(b"wasp").len(), 64);
        assert_eq!(verify_magic_bytes_core(b"%PDF-1.7"), Some("application/pdf"));
        assert_eq!(verify_magic_bytes_core(b"MZ\x90\x00"), None);
    }
}
