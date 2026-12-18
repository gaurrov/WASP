use sha2::{Digest, Sha256};

/// Allowed document magic-byte signatures for AICTE approval uploads.
#[derive(Debug, PartialEq, Eq)]
pub enum DetectedFileType {
    Pdf,
    Png,
    Jpeg,
    Tiff,
    Webp,
}

impl DetectedFileType {
    pub fn mime(&self) -> &'static str {
        match self {
            Self::Pdf => "application/pdf",
            Self::Png => "image/png",
            Self::Jpeg => "image/jpeg",
            Self::Tiff => "image/tiff",
            Self::Webp => "image/webp",
        }
    }
}

/// Inspect raw file bytes (magic bytes) to verify the file is an allowed PDF or image.
pub fn sniff_allowed_magic(bytes: &[u8]) -> Option<DetectedFileType> {
    if bytes.len() >= 5 && &bytes[..5] == b"%PDF-" {
        return Some(DetectedFileType::Pdf);
    }
    if bytes.len() >= 8 && &bytes[..8] == b"\x89PNG\r\n\x1a\n" {
        return Some(DetectedFileType::Png);
    }
    if bytes.len() >= 3 && &bytes[..3] == b"\xFF\xD8\xFF" {
        return Some(DetectedFileType::Jpeg);
    }
    if bytes.len() >= 4
        && (&bytes[..4] == b"II*\x00" || &bytes[..4] == b"MM\x00*")
    {
        return Some(DetectedFileType::Tiff);
    }
    if bytes.len() >= 12 && &bytes[..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        return Some(DetectedFileType::Webp);
    }
    None
}

/// Compute lowercase hex SHA-256 digest of a byte slice.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

/// Extract the uploaded file part from a `multipart/form-data` body and verify its magic bytes.
/// Returns `Ok((DetectedFileType, sha256_hex))` if valid, or `Err(reason)` if rejected.
pub fn inspect_multipart_upload(
    content_type: &str,
    body: &[u8],
) -> Result<(DetectedFileType, String), String> {
    let boundary = content_type
        .split(';')
        .find_map(|p| {
            let trimmed = p.trim();
            trimmed
                .strip_prefix("boundary=")
                .map(|b| b.trim_matches('"').to_string())
        })
        .ok_or_else(|| "missing multipart boundary".to_string())?;

    let marker = format!("--{boundary}");
    let marker_bytes = marker.as_bytes();

    // Scan each part in the multipart payload for a part containing `filename=`.
    let mut pos = 0;
    while let Some(idx) = find_subsequence(&body[pos..], marker_bytes) {
        let part_start = pos + idx + marker_bytes.len();
        if body[part_start..].starts_with(b"--") {
            break;
        }
        let next_idx = find_subsequence(&body[part_start..], marker_bytes)
            .map(|n| part_start + n)
            .unwrap_or(body.len());
        let part = &body[part_start..next_idx];

        if let Some(hdr_end) = find_subsequence(part, b"\r\n\r\n") {
            let headers = String::from_utf8_lossy(&part[..hdr_end]);
            if headers.contains("filename=") {
                let mut payload = &part[hdr_end + 4..];
                if payload.ends_with(b"\r\n") {
                    payload = &payload[..payload.len() - 2];
                }
                if payload.is_empty() {
                    return Err("uploaded file is empty".to_string());
                }
                let kind = sniff_allowed_magic(payload).ok_or_else(|| {
                    "disallowed or spoofed file type: only PDF, PNG, JPEG, TIFF, and WebP are permitted".to_string()
                })?;
                return Ok((kind, sha256_hex(payload)));
            }
        }
        pos = next_idx;
    }

    Err("no file part found in multipart upload".to_string())
}

/// O(n + m) Knuth-Morris-Pratt (KMP) byte-slice search with zero external crates.
fn find_subsequence(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    let m = needle.len();
    if m == 0 {
        return Some(0);
    }
    if m > haystack.len() {
        return None;
    }
    let mut lps = vec![0usize; m];
    let mut len = 0usize;
    let mut i = 1usize;
    while i < m {
        if needle[i] == needle[len] {
            len += 1;
            lps[i] = len;
            i += 1;
        } else if len != 0 {
            len = lps[len - 1];
        } else {
            lps[i] = 0;
            i += 1;
        }
    }
    let (mut hi, mut ni) = (0usize, 0usize);
    while hi < haystack.len() {
        if haystack[hi] == needle[ni] {
            hi += 1;
            ni += 1;
            if ni == m {
                return Some(hi - m);
            }
        } else if ni != 0 {
            ni = lps[ni - 1];
        } else {
            hi += 1;
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_valid_pdf_and_png_magic_bytes() {
        assert_eq!(sniff_allowed_magic(b"%PDF-1.7\n..."), Some(DetectedFileType::Pdf));
        assert_eq!(
            sniff_allowed_magic(b"\x89PNG\r\n\x1a\nrest"),
            Some(DetectedFileType::Png)
        );
        assert_eq!(sniff_allowed_magic(b"\xFF\xD8\xFF\xE0"), Some(DetectedFileType::Jpeg));
    }

    #[test]
    fn rejects_exe_elf_and_html_spoofs() {
        assert_eq!(sniff_allowed_magic(b"MZ\x90\x00\x03\x00"), None);
        assert_eq!(sniff_allowed_magic(b"\x7fELF\x02\x01"), None);
        assert_eq!(sniff_allowed_magic(b"<script>alert(1)</script>"), None);
    }

    #[test]
    fn multipart_firewall_hashes_valid_pdf_and_blocks_fake_pdf() {
        let ct = "multipart/form-data; boundary=BOUND";
        let valid_body = b"--BOUND\r\nContent-Disposition: form-data; name=\"file\"; filename=\"noc.pdf\"\r\nContent-Type: application/pdf\r\n\r\n%PDF-1.4\nhello\r\n--BOUND--\r\n";
        let (kind, digest) = inspect_multipart_upload(ct, valid_body).unwrap();
        assert_eq!(kind, DetectedFileType::Pdf);
        assert_eq!(digest.len(), 64);

        let fake_body = b"--BOUND\r\nContent-Disposition: form-data; name=\"file\"; filename=\"noc.pdf\"\r\nContent-Type: application/pdf\r\n\r\nMZ\x90\x00not-a-pdf\r\n--BOUND--\r\n";
        assert!(inspect_multipart_upload(ct, fake_body).is_err());
    }
}
