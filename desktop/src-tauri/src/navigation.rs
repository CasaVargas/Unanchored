//! Where the window may go. Pure, so it can be tested without a window.

use tauri::Url;

#[derive(Debug, PartialEq, Eq)]
pub enum Nav {
    /// The bundled page or the running core.
    Allow,
    /// An ordinary web link: open it in the default browser, not in the window.
    External,
    Deny,
}

/// `local` is the bundled page's URL. `port` is the running core's port, if any.
pub fn decide(url: &Url, local: &Url, port: Option<u16>) -> Nav {
    let same_origin = |a: &Url, b: &Url| {
        a.scheme() == b.scheme()
            && a.host_str() == b.host_str()
            && a.port_or_known_default() == b.port_or_known_default()
    };
    if same_origin(url, local) {
        return Nav::Allow;
    }
    match url.scheme() {
        // downloads the dashboard makes from its own data
        "blob" => match Url::parse(url.path()) {
            Ok(inner) if inner.scheme() != "blob" && decide(&inner, local, port) == Nav::Allow => Nav::Allow,
            _ => Nav::Deny,
        },
        "http" | "https" => {
            let loopback = match url.host() {
                Some(url::Host::Ipv4(ip)) => ip.is_loopback() || ip.is_unspecified(),
                Some(url::Host::Ipv6(ip)) => ip.is_loopback() || ip.is_unspecified(),
                Some(url::Host::Domain(name)) => {
                    let name = name.trim_end_matches('.').to_ascii_lowercase();
                    name == "localhost" || name.ends_with(".localhost")
                }
                None => return Nav::Deny,
            };
            let core = url.scheme() == "http"
                && url.host_str() == Some("127.0.0.1")
                && port.is_some()
                && url.port() == port;
            if core {
                Nav::Allow
            } else if loopback {
                Nav::Deny
            } else {
                Nav::External
            }
        }
        _ => Nav::Deny,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn u(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn navigation_allow_list() {
        let local = u("tauri://localhost/index.html");
        let core = Some(4472);
        assert_eq!(decide(&u("http://127.0.0.1:4472/"), &local, core), Nav::Allow);
        assert_eq!(decide(&u("http://127.0.0.1:4472/printer/x?y=1#z"), &local, core), Nav::Allow);
        assert_eq!(decide(&u("tauri://localhost/index.html#failed"), &local, core), Nav::Allow);
        assert_eq!(decide(&u("blob:http://127.0.0.1:4472/5f0c"), &local, core), Nav::Allow);
        // another local port, or no core running
        assert_eq!(decide(&u("http://127.0.0.1:4473/"), &local, core), Nav::Deny);
        assert_eq!(decide(&u("http://127.0.0.1:4472/"), &local, None), Nav::Deny);
        assert_eq!(decide(&u("http://localhost:4472/"), &local, core), Nav::Deny);
        assert_eq!(decide(&u("http://[::1]:4472/"), &local, core), Nav::Deny);
        assert_eq!(decide(&u("https://127.0.0.1:4472/"), &local, core), Nav::Deny);
        assert_eq!(decide(&u("tauri://evil/index.html"), &local, core), Nav::Deny);
        assert_eq!(decide(&u("blob:https://example.com/5f0c"), &local, core), Nav::Deny);
        // web links leave the app
        assert_eq!(decide(&u("https://casavargas.app/nimbus/"), &local, core), Nav::External);
        assert_eq!(decide(&u("http://beltr.app"), &local, core), Nav::External);
        // never
        for bad in ["file:///etc/passwd", "javascript:alert(1)", "data:text/html,hi", "about:blank", "ftp://x.org/"] {
            assert_eq!(decide(&u(bad), &local, core), Nav::Deny, "{bad}");
        }
        // under `tauri dev` the bundled page comes from the CLI's own server
        let dev = u("http://localhost:1430/index.html");
        assert_eq!(decide(&u("http://localhost:1430/index.html#failed"), &dev, core), Nav::Allow);
        assert_eq!(decide(&u("http://localhost:1431/"), &dev, core), Nav::Deny);
    }
}
