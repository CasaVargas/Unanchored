//! Removes identifiers from a log line before it is kept or shown.

use regex::Regex;
use std::sync::LazyLock;

/// The same rule as `IDENTIFIER` in tools/console.py.
static IDENTIFIER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\b(UUID|SN|MAC|SERIAL)\s*[:=]\s*\S+").unwrap());
static MAC: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b").unwrap());
/// 24 or more hex or base64url characters: keys, tokens, device IDs.
static TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[A-Za-z0-9_-]{24,}").unwrap());

/// Removes identifiers, keys and the home folder from one log line.
pub fn line(s: &str) -> String {
    let home = std::env::var("HOME").unwrap_or_default();
    with_home(s, &home)
}

fn with_home(s: &str, home: &str) -> String {
    let mut out = if home.len() > 1 { s.replace(home.trim_end_matches('/'), "~") } else { s.to_string() };
    out = IDENTIFIER.replace_all(&out, "${1}:[removed]").into_owned();
    out = MAC.replace_all(&out, "[removed]").into_owned();
    TOKEN.replace_all(&out, "[removed]").into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redact_removes_identifiers() {
        assert_eq!(line("SN: ABC123 connected"), "SN:[removed] connected");
        assert_eq!(line("uuid=1234-xyz ok"), "uuid:[removed] ok");
        assert_eq!(line("Serial : X9"), "Serial:[removed]");
        assert_eq!(line("printer at 0a:1B:2c:3D:4e:5F found"), "printer at [removed] found");
        assert_eq!(line("printer at 0a-1b-2c-3d-4e-5f"), "printer at [removed]");
        assert_eq!(
            line("token 0123456789abcdef0123456789abcdef end"),
            "token [removed] end"
        );
        assert_eq!(line("key aB3_dE6-gH9iJ2kL5mN8oP1q end"), "key [removed] end");
        let home = std::env::var("HOME").unwrap();
        assert_eq!(
            line(&format!("Could not open {home}/Library/x.json")),
            "Could not open ~/Library/x.json"
        );
        let plain = "Listening on 127.0.0.1 port 4472, layer 12 of 300";
        assert_eq!(line(plain), plain);
        assert_eq!(line("short abcdef0123"), "short abcdef0123");
    }
}
