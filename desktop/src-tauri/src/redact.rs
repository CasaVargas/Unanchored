//! Removes identifiers from a log line before it is kept or shown.

use regex::Regex;
use std::sync::LazyLock;

/// The `IDENTIFIER` rule in tools/console.py, also with quotes around the label
/// or the value, as in JSON (`"sn": "X"`) and Python reprs (`'sn': 'X'`).
static IDENTIFIER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)["']?\b(UUID|SN|MAC|SERIAL)\b["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|\S+)"#).unwrap()
});
static MAC: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b").unwrap());
/// IPv4 addresses. Loopback and 0.0.0.0 stay: they identify nothing.
static IPV4: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b").unwrap());
/// Standard base64 runs (with + and /). Removed only when they mix digits, upper
/// and lower case, as keys do, so file paths in tracebacks stay readable.
static BASE64: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[A-Za-z0-9+/_-]{24,}={0,2}").unwrap());
/// 24 or more hex or base64url characters: keys, tokens, device IDs.
static TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[A-Za-z0-9_-]{24,}").unwrap());

/// Removes identifiers, addresses, keys and the home folder from one log line.
pub fn line(s: &str) -> String {
    let home = std::env::var(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).unwrap_or_default();
    with_home(s, &home)
}

/// The home folder as "~". On Windows it is written in any case, and with `\`, with
/// `\\` (Python and JSON strings) or with `/` between the folders.
fn without_home(s: &str, home: &str) -> String {
    let home = home.trim_end_matches(['/', '\\']);
    if home.len() < 2 {
        return s.to_string();
    }
    if !home.contains('\\') {
        return s.replace(home, "~");
    }
    let folders: Vec<String> = home.split('\\').map(regex::escape).collect();
    match Regex::new(&format!("(?i){}", folders.join(r"(?:\\{1,2}|/)"))) {
        Ok(pattern) => pattern.replace_all(s, "~").into_owned(),
        Err(_) => s.to_string(),
    }
}

fn with_home(s: &str, home: &str) -> String {
    let mut out = without_home(s, home);
    out = IDENTIFIER.replace_all(&out, "${1}:[removed]").into_owned();
    out = MAC.replace_all(&out, "[removed]").into_owned();
    out = IPV4
        .replace_all(&out, |c: &regex::Captures| {
            let octets: Vec<u32> = (1..=4).map(|i| c[i].parse().unwrap_or(999)).collect();
            let keep = octets.iter().any(|o| *o > 255) || octets[0] == 127 || octets.iter().all(|o| *o == 0);
            if keep { c[0].to_string() } else { "[removed]".to_string() }
        })
        .into_owned();
    out = BASE64
        .replace_all(&out, |c: &regex::Captures| {
            let run = &c[0];
            let key = run.bytes().any(|b| b.is_ascii_digit())
                && run.bytes().any(|b| b.is_ascii_uppercase())
                && run.bytes().any(|b| b.is_ascii_lowercase());
            if key { "[removed]".to_string() } else { run.to_string() }
        })
        .into_owned();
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
        assert_eq!(
            with_home("Could not open /Users/jon/Library/x.json", "/Users/jon"),
            "Could not open ~/Library/x.json"
        );
        let plain = "Listening on 127.0.0.1 port 4472, layer 12 of 300";
        assert_eq!(line(plain), plain);
        assert_eq!(line("short abcdef0123"), "short abcdef0123");
    }

    #[test]
    fn redact_windows_home() {
        let home = r"C:\Users\Jörg Smith";
        for (text, clean) in [
            (r"Could not open C:\Users\Jörg Smith\AppData\x.json", r"Could not open ~\AppData\x.json"),
            (r"denied: 'c:\\users\\jörg smith\\AppData'", r"denied: '~\\AppData'"),
            ("C:/Users/Jörg Smith/AppData/x", "~/AppData/x"),
        ] {
            assert_eq!(with_home(text, home), clean);
        }
        assert_eq!(with_home(r"C:\Windows\x", home), r"C:\Windows\x");
    }

    #[test]
    fn redact_quoted_ips_and_base64() {
        assert_eq!(line(r#"{"sn": "AK7001234", "ok": true}"#), r#"{sn:[removed], "ok": true}"#);
        assert_eq!(line("{'Serial': 'AK7 001', 'x': 1}"), "{Serial:[removed], 'x': 1}");
        assert_eq!(line("mac='0a:1b:2c:3d:4e:5f'"), "mac:[removed]");
        assert_eq!(line("key AbC+dEf/123ghIJKlmnOPq456rsT== end"), "key [removed] end");
        assert_eq!(line("printer 192.168.1.40 replied"), "printer [removed] replied");
        assert_eq!(line("10.0.0.7:6000 closed"), "[removed]:6000 closed");
        // loopback is not an identifier, and the core's own log lines use it
        let access = r#"127.0.0.1 - - [14/Dec/2026 15:10:07] "GET / HTTP/1.1" 200 -"#;
        assert_eq!(line(access), access);
        assert_eq!(line("listening on 0.0.0.0"), "listening on 0.0.0.0");
        assert_eq!(line("version 3.12.15 and 999.1.1.1"), "version 3.12.15 and 999.1.1.1");
        // a traceback path stays readable
        let trace = r#"  File "~/Github/Unanchored/tools/serve.py", line 80, in main"#;
        assert_eq!(line(trace), trace);
    }
}
