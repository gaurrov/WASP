mod audit;
mod firewall;

use std::{
    collections::HashMap,
    net::SocketAddr,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

use axum::{
    body::Body,
    extract::{ConnectInfo, Request, State},
    http::{HeaderName, HeaderValue, Method, StatusCode},
    response::{IntoResponse, Response},
    routing::any,
    Json, Router,
};
use jsonwebtoken::{decode, Algorithm, DecodingKey, Validation};
use serde::{Deserialize, Serialize};
use tracing::{info, warn};
use uuid::Uuid;

const ACCESS_COOKIE_NAME: &str = "wasp_access_token";

#[derive(Clone)]
struct AppState {
    upstream_url: String,
    jwt_secret: String,
    client: reqwest::Client,
    limiter: Arc<RateLimiter>,
}

#[derive(Debug, Serialize, Deserialize)]
struct AccessClaims {
    sub: String,
    #[serde(default)]
    typ: String,
    #[serde(default)]
    role: String,
    exp: usize,
}

struct RateLimiter {
    max_requests: usize,
    window: Duration,
    /// O(1) space per IP: (request_count, window_start) with bounded eviction.
    hits: Mutex<HashMap<String, (usize, Instant)>>,
}

impl RateLimiter {
    fn new(max_requests: usize, window_secs: u64) -> Self {
        Self {
            max_requests,
            window: Duration::from_secs(window_secs),
            hits: Mutex::new(HashMap::new()),
        }
    }

    fn allow(&self, key: &str) -> bool {
        let now = Instant::now();
        let mut map = self.hits.lock().unwrap_or_else(|e| e.into_inner());
        if map.len() > 4096 {
            map.retain(|_, (_, start)| now.duration_since(*start) < self.window);
        }
        let entry = map.entry(key.to_string()).or_insert((0, now));
        if now.duration_since(entry.1) >= self.window {
            *entry = (1, now);
            return true;
        }
        if entry.0 >= self.max_requests {
            return false;
        }
        entry.0 += 1;
        true
    }
}

fn is_public_path(path: &str, method: &Method) -> bool {
    if method == Method::OPTIONS {
        return true;
    }
    path == "/gateway/health"
        || path == "/api/health"
        || path.starts_with("/api/auth/")
        || path.starts_with("/api/public/")
        || path == "/docs"
        || path.starts_with("/docs/")
        || path == "/openapi.json"
        || path == "/redoc"
}

fn extract_token(req: &Request) -> Option<String> {
    if let Some(auth_val) = req.headers().get(http::header::AUTHORIZATION) {
        if let Ok(s) = auth_val.to_str() {
            if let Some(tok) = s.strip_prefix("Bearer ").or_else(|| s.strip_prefix("bearer ")) {
                let trimmed = tok.trim();
                if !trimmed.is_empty() {
                    return Some(trimmed.to_string());
                }
            }
        }
    }
    if let Some(cookie_val) = req.headers().get(http::header::COOKIE) {
        if let Ok(s) = cookie_val.to_str() {
            for part in s.split(';') {
                let kv = part.trim();
                if let Some(val) = kv.strip_prefix(&format!("{ACCESS_COOKIE_NAME}=")) {
                    let trimmed = val.trim();
                    if !trimmed.is_empty() {
                        return Some(trimmed.to_string());
                    }
                }
            }
        }
    }
    None
}

fn verify_access_jwt(token: &str, secret: &str) -> Result<AccessClaims, String> {
    let mut validation = Validation::new(Algorithm::HS256);
    validation.validate_exp = true;
    let data = decode::<AccessClaims>(
        token,
        &DecodingKey::from_secret(secret.as_bytes()),
        &validation,
    )
    .map_err(|e| format!("invalid token: {e}"))?;

    if !data.claims.typ.is_empty() && data.claims.typ != "access" {
        return Err("token is not an access token".to_string());
    }
    Ok(data.claims)
}

fn attach_security_headers(resp: &mut Response, request_id: &str) {
    let headers = resp.headers_mut();
    if let Ok(v) = HeaderValue::from_str(request_id) {
        headers.insert(HeaderName::from_static("x-request-id"), v);
    }
    headers.insert(
        HeaderName::from_static("x-content-type-options"),
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(
        HeaderName::from_static("x-frame-options"),
        HeaderValue::from_static("DENY"),
    );
    headers.insert(
        HeaderName::from_static("referrer-policy"),
        HeaderValue::from_static("strict-origin-when-cross-origin"),
    );
    headers.insert(
        HeaderName::from_static("permissions-policy"),
        HeaderValue::from_static("camera=(), microphone=(), geolocation=()"),
    );
    headers.insert(
        HeaderName::from_static("strict-transport-security"),
        HeaderValue::from_static("max-age=63072000; includeSubDomains"),
    );
    headers.insert(
        HeaderName::from_static("content-security-policy"),
        HeaderValue::from_static(
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'",
        ),
    );
    headers.insert(
        HeaderName::from_static("x-gateway"),
        HeaderValue::from_static("wasp-rust-gateway/0.1"),
    );
}

async fn gateway_handler(
    State(state): State<AppState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
    req: Request,
) -> Response {
    let request_id = req
        .headers()
        .get("x-request-id")
        .and_then(|v| v.to_str().ok())
        .map(|s| s.to_string())
        .unwrap_or_else(|| Uuid::new_v4().to_string());

    let path = req.uri().path().to_string();
    let method = req.method().clone();

    if path == "/gateway/health" {
        let mut resp = Json(serde_json::json!({
            "status": "ok",
            "service": "wasp-rust-gateway"
        }))
        .into_response();
        attach_security_headers(&mut resp, &request_id);
        return resp;
    }

    let client_key = addr.ip().to_string();
    if !state.limiter.allow(&client_key) {
        warn!(client = %client_key, path = %path, "rate limit exceeded");
        let mut resp = (
            StatusCode::TOO_MANY_REQUESTS,
            Json(serde_json::json!({ "detail": "Rate limit exceeded. Please slow down." })),
        )
            .into_response();
        attach_security_headers(&mut resp, &request_id);
        return resp;
    }

    let verified_claims = if !is_public_path(&path, &method) {
        match extract_token(&req) {
            Some(tok) => match verify_access_jwt(&tok, &state.jwt_secret) {
                Ok(claims) => Some(claims),
                Err(reason) => {
                    warn!(path = %path, reason = %reason, "jwt rejected at rust gateway");
                    let mut resp = (
                        StatusCode::UNAUTHORIZED,
                        Json(serde_json::json!({ "detail": "Invalid or expired credentials" })),
                    )
                        .into_response();
                    attach_security_headers(&mut resp, &request_id);
                    return resp;
                }
            },
            None => {
                let mut resp = (
                    StatusCode::UNAUTHORIZED,
                    Json(serde_json::json!({ "detail": "Not authenticated" })),
                )
                    .into_response();
                attach_security_headers(&mut resp, &request_id);
                return resp;
            }
        }
    } else {
        None
    };

    if path == "/gateway/audit/verify" && method == Method::POST {
        let role = verified_claims
            .as_ref()
            .map(|c| c.role.as_str())
            .unwrap_or("");
        if !matches!(role, "admin" | "reviewer" | "authority") {
            let mut resp = (
                StatusCode::FORBIDDEN,
                Json(serde_json::json!({ "detail": "Insufficient role for audit verification" })),
            )
                .into_response();
            attach_security_headers(&mut resp, &request_id);
            return resp;
        }
        let body_bytes = match axum::body::to_bytes(req.into_body(), 20 * 1024 * 1024).await {
            Ok(b) => b,
            Err(_) => {
                let mut resp = (
                    StatusCode::PAYLOAD_TOO_LARGE,
                    Json(serde_json::json!({ "detail": "Audit payload exceeds 20 MB limit" })),
                )
                    .into_response();
                attach_security_headers(&mut resp, &request_id);
                return resp;
            }
        };
        let events: Vec<audit::AuditEventInput> = match serde_json::from_slice(&body_bytes) {
            Ok(e) => e,
            Err(e) => {
                let mut resp = (
                    StatusCode::BAD_REQUEST,
                    Json(serde_json::json!({ "detail": format!("Invalid audit JSON: {e}") })),
                )
                    .into_response();
                attach_security_headers(&mut resp, &request_id);
                return resp;
            }
        };
        let mut resp = Json(audit::verify_chain(&events)).into_response();
        attach_security_headers(&mut resp, &request_id);
        return resp;
    }

    let path_and_query = req
        .uri()
        .path_and_query()
        .map(|pq| pq.as_str())
        .unwrap_or("/");
    let target_url = format!("{}{}", state.upstream_url.trim_end_matches('/'), path_and_query);

    let (parts, body) = req.into_parts();
    let body_bytes = match axum::body::to_bytes(body, 50 * 1024 * 1024).await {
        Ok(b) => b,
        Err(_) => {
            let mut resp = (
                StatusCode::PAYLOAD_TOO_LARGE,
                Json(serde_json::json!({ "detail": "Request payload exceeds 50 MB limit" })),
            )
                .into_response();
            attach_security_headers(&mut resp, &request_id);
            return resp;
        }
    };

    let is_doc_upload = method == Method::POST
        && path.starts_with("/api/applications/")
        && path.ends_with("/documents");
    let mut upload_meta: Option<(&'static str, String)> = None;
    if is_doc_upload {
        let ct = parts
            .headers
            .get(http::header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("");
        if ct.starts_with("multipart/form-data") {
            match firewall::inspect_multipart_upload(ct, &body_bytes) {
                Ok((kind, sha256)) => {
                    upload_meta = Some((kind.mime(), sha256));
                }
                Err(reason) => {
                    warn!(path = %path, reason = %reason, "upload blocked by rust firewall");
                    let mut resp = (
                        StatusCode::UNSUPPORTED_MEDIA_TYPE,
                        Json(serde_json::json!({ "detail": reason })),
                    )
                        .into_response();
                    attach_security_headers(&mut resp, &request_id);
                    return resp;
                }
            }
        }
    }

    let mut upstream_req = state.client.request(parts.method, &target_url);
    for (name, value) in &parts.headers {
        if name == http::header::HOST {
            continue;
        }
        upstream_req = upstream_req.header(name, value);
    }
    upstream_req = upstream_req
        .header("x-request-id", &request_id)
        .header("x-forwarded-for", &client_key);

    if let Some((mime, sha256)) = upload_meta {
        upstream_req = upstream_req
            .header("x-sniffed-mime", mime)
            .header("x-upload-sha256", sha256);
    }

    if let Some(claims) = verified_claims {
        upstream_req = upstream_req
            .header("x-verified-user-id", claims.sub)
            .header("x-verified-role", claims.role);
    }

    let upstream_resp = match upstream_req.body(body_bytes).send().await {
        Ok(r) => r,
        Err(e) => {
            warn!(error = %e, target = %target_url, "upstream backend unreachable");
            let mut resp = (
                StatusCode::BAD_GATEWAY,
                Json(serde_json::json!({ "detail": "Upstream AI/ML backend unavailable" })),
            )
                .into_response();
            attach_security_headers(&mut resp, &request_id);
            return resp;
        }
    };

    let status = upstream_resp.status();
    let upstream_headers = upstream_resp.headers().clone();
    let resp_bytes = upstream_resp.bytes().await.unwrap_or_default();

    let mut response = Response::new(Body::from(resp_bytes));
    *response.status_mut() = status;
    for (name, value) in &upstream_headers {
        if name == http::header::TRANSFER_ENCODING || name == http::header::CONTENT_LENGTH {
            continue;
        }
        response.headers_mut().append(name, value.clone());
    }
    attach_security_headers(&mut response, &request_id);
    response
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "wasp_gateway=info".into()),
        )
        .init();

    let upstream_url =
        std::env::var("WASP_UPSTREAM_URL").unwrap_or_else(|_| "http://backend:8001".to_string());
    let jwt_secret = std::env::var("WASP_JWT_SECRET")
        .unwrap_or_else(|_| "dev-only-insecure-secret-change-me-0000".to_string());
    let rate_limit: usize = std::env::var("WASP_GATEWAY_RATE_LIMIT")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(240);
    let port: u16 = std::env::var("WASP_GATEWAY_PORT")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(8000);

    let state = AppState {
        upstream_url: upstream_url.clone(),
        jwt_secret,
        client: reqwest::Client::builder()
            .timeout(Duration::from_secs(120))
            .build()
            .expect("failed to build reqwest client"),
        limiter: Arc::new(RateLimiter::new(rate_limit, 60)),
    };

    let app = Router::new()
        .route("/", any(gateway_handler))
        .route("/{*path}", any(gateway_handler))
        .with_state(state);

    let addr = SocketAddr::from(([0, 0, 0, 0], port));
    info!(%addr, %upstream_url, "WASP Rust Security Gateway listening");
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .await
    .unwrap();
}

#[cfg(test)]
mod tests {
    use super::*;
    use jsonwebtoken::{encode, EncodingKey, Header};

    #[test]
    fn public_paths_allow_health_auth_and_docs() {
        assert!(is_public_path("/gateway/health", &Method::GET));
        assert!(is_public_path("/api/health", &Method::GET));
        assert!(is_public_path("/api/auth/login", &Method::POST));
        assert!(is_public_path("/api/public/institutions", &Method::GET));
        assert!(is_public_path("/docs", &Method::GET));
        assert!(is_public_path("/api/applications", &Method::OPTIONS));
        assert!(!is_public_path("/api/applications", &Method::GET));
        assert!(!is_public_path("/api/findings/123", &Method::PATCH));
    }

    #[test]
    fn jwt_verification_accepts_valid_access_token_and_rejects_wrong_typ() {
        let secret = "test-secret-123";
        let exp = (std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs()
            + 3600) as usize;

        let valid = encode(
            &Header::new(Algorithm::HS256),
            &AccessClaims {
                sub: "user-1".into(),
                typ: "access".into(),
                role: "reviewer".into(),
                exp,
            },
            &EncodingKey::from_secret(secret.as_bytes()),
        )
        .unwrap();
        let claims = verify_access_jwt(&valid, secret).unwrap();
        assert_eq!(claims.sub, "user-1");
        assert_eq!(claims.role, "reviewer");

        let mfa = encode(
            &Header::new(Algorithm::HS256),
            &AccessClaims {
                sub: "user-1".into(),
                typ: "mfa_challenge".into(),
                role: "".into(),
                exp,
            },
            &EncodingKey::from_secret(secret.as_bytes()),
        )
        .unwrap();
        assert!(verify_access_jwt(&mfa, secret).is_err());
    }

    #[test]
    fn rate_limiter_blocks_after_threshold() {
        let limiter = RateLimiter::new(2, 60);
        assert!(limiter.allow("127.0.0.1"));
        assert!(limiter.allow("127.0.0.1"));
        assert!(!limiter.allow("127.0.0.1"));
        assert!(limiter.allow("10.0.0.2"));
    }
}
