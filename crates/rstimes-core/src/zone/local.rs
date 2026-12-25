//! Shared local timezone identity and lazily resolved native rules.

use super::temporal_zone::Zone;
use std::borrow::Cow;
use std::sync::OnceLock;

// Identity is backend-independent. Each backend caches its own representation.
static LOCAL_IDENTITY: OnceLock<String> = OnceLock::new();
static LOCAL_RULES: OnceLock<Zone> = OnceLock::new();

/// Read the first successful local identity without triggering discovery.
pub fn local_timezone_identity() -> Option<&'static str> {
    LOCAL_IDENTITY.get().map(String::as_str)
}

/// Publish a candidate only after its backend has validated it.
/// Always return the winning identity, even if another caller published first.
pub fn publish_local_timezone_identity(name: &str) -> &'static str {
    LOCAL_IDENTITY.get_or_init(|| name.to_owned()).as_str()
}

/// Discover the system IANA name without reading `TZ` or publishing a result.
pub fn system_timezone_name() -> Result<String, iana_time_zone::GetTimezoneError> {
    iana_time_zone::get_timezone()
}

/// Resolve native rules only when needed. Discovery and rule failures are retryable.
pub fn local_zone_rules() -> Result<Zone, String> {
    if let Some(zone) = LOCAL_RULES.get() {
        return Ok(zone.clone());
    }
    let key = if let Some(key) = local_timezone_identity() {
        Cow::Borrowed(key)
    } else {
        Cow::Owned(match std::env::var("TZ") {
            Ok(name) => name.strip_prefix(':').unwrap_or(&name).to_owned(),
            Err(std::env::VarError::NotPresent) => system_timezone_name()
                .map_err(|error| format!("local timezone is unavailable: {error}"))?,
            Err(std::env::VarError::NotUnicode(_)) => {
                return Err("local timezone TZ environment variable is not valid UTF-8".into());
            }
        })
    };
    let load = |key: &str| {
        Zone::named(key).map_err(|error| {
            format!(
                "local timezone {} is unavailable: {error}",
                crate::error::native_text_preview(key, '"')
            )
        })
    };
    let zone = load(&key)?;
    let winner = publish_local_timezone_identity(&key);
    let zone = if winner == key.as_ref() {
        zone
    } else {
        load(winner)?
    };
    Ok(LOCAL_RULES.get_or_init(|| zone).clone())
}
