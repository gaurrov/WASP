use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const GENESIS: &str = "0000000000000000000000000000000000000000000000000000000000000000";

#[derive(Debug, Deserialize)]
pub struct AuditEventInput {
    pub id: String,
    pub application_id: Option<String>,
    pub seq: i64,
    pub event_type: String,
    pub from_status: Option<String>,
    pub to_status: Option<String>,
    pub actor_id: Option<String>,
    pub payload: serde_json::Value,
    pub created_at: String,
    pub prev_hash: String,
    pub hash: String,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct AuditVerifyResult {
    pub valid: bool,
    pub checked: usize,
    pub broken_at_seq: Option<i64>,
    pub reason: Option<String>,
}

/// Recursively sort JSON object keys to match Python's `json.dumps(..., sort_keys=True, separators=(",", ":"))`.
fn canonicalize_value(v: &serde_json::Value) -> serde_json::Value {
    match v {
        serde_json::Value::Object(map) => {
            let mut sorted = serde_json::Map::new();
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            for k in keys {
                sorted.insert(k.clone(), canonicalize_value(&map[k]));
            }
            serde_json::Value::Object(sorted)
        }
        serde_json::Value::Array(arr) => {
            serde_json::Value::Array(arr.iter().map(canonicalize_value).collect())
        }
        other => other.clone(),
    }
}

pub fn compute_event_hash(prev: &str, ev: &AuditEventInput) -> String {
    let canonical_obj = serde_json::json!({
        "actor_id": ev.actor_id,
        "application_id": ev.application_id,
        "created_at": ev.created_at,
        "event_type": ev.event_type,
        "from_status": ev.from_status,
        "id": ev.id,
        "payload": canonicalize_value(&ev.payload),
        "seq": ev.seq,
        "to_status": ev.to_status,
    });
    let serialized = serde_json::to_string(&canonical_obj).unwrap_or_default();
    let mut hasher = Sha256::new();
    hasher.update(prev.as_bytes());
    hasher.update(serialized.as_bytes());
    hex::encode(hasher.finalize())
}

/// Verify an ordered list of audit events against the SHA-256 hash chain starting from GENESIS.
pub fn verify_chain(events: &[AuditEventInput]) -> AuditVerifyResult {
    let mut expected_prev = GENESIS.to_string();
    for (idx, ev) in events.iter().enumerate() {
        if ev.prev_hash != expected_prev {
            return AuditVerifyResult {
                valid: false,
                checked: idx,
                broken_at_seq: Some(ev.seq),
                reason: Some("prev_hash mismatch".to_string()),
            };
        }
        let expected_hash = compute_event_hash(&expected_prev, ev);
        if ev.hash != expected_hash {
            return AuditVerifyResult {
                valid: false,
                checked: idx,
                broken_at_seq: Some(ev.seq),
                reason: Some("event hash tampered".to_string()),
            };
        }
        expected_prev = ev.hash.clone();
    }
    AuditVerifyResult {
        valid: true,
        checked: events.len(),
        broken_at_seq: None,
        reason: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn verifies_intact_chain_and_detects_tampering() {
        let mut ev1 = AuditEventInput {
            id: "evt-1".into(),
            application_id: Some("app-1".into()),
            seq: 1,
            event_type: "application.submitted".into(),
            from_status: Some("draft".into()),
            to_status: Some("submitted".into()),
            actor_id: Some("user-1".into()),
            payload: serde_json::json!({"b": 2, "a": 1}),
            created_at: "2026-12-18T10:00:00.000000+00:00".into(),
            prev_hash: GENESIS.into(),
            hash: String::new(),
        };
        ev1.hash = compute_event_hash(GENESIS, &ev1);

        let mut ev2 = AuditEventInput {
            id: "evt-2".into(),
            application_id: Some("app-1".into()),
            seq: 2,
            event_type: "finding.reviewed".into(),
            from_status: Some("submitted".into()),
            to_status: Some("under_review".into()),
            actor_id: Some("user-2".into()),
            payload: serde_json::json!({"verdict": "confirmed"}),
            created_at: "2026-12-18T10:05:00.000000+00:00".into(),
            prev_hash: ev1.hash.clone(),
            hash: String::new(),
        };
        ev2.hash = compute_event_hash(&ev1.hash, &ev2);

        let ok = verify_chain(&[ev1, ev2]);
        assert!(ok.valid);
        assert_eq!(ok.checked, 2);

        // Tamper with payload of ev2
        let mut tampered = AuditEventInput {
            id: "evt-1".into(),
            application_id: Some("app-1".into()),
            seq: 1,
            event_type: "application.submitted".into(),
            from_status: Some("draft".into()),
            to_status: Some("approved".into()), // tampered
            actor_id: Some("user-1".into()),
            payload: serde_json::json!({"b": 2, "a": 1}),
            created_at: "2026-12-18T10:00:00.000000+00:00".into(),
            prev_hash: GENESIS.into(),
            hash: "deadbeef".into(),
        };
        let bad = verify_chain(&[tampered]);
        assert!(!bad.valid);
        assert_eq!(bad.broken_at_seq, Some(1));
    }
}
