//! Native alert, confirm and prompt for the window's web view.
//!
//! WKWebView shows no dialog for `alert()`, `confirm()` or `prompt()` unless its
//! UI delegate answers them, and the delegate Tauri installs does not. Without
//! this file `confirm()` returns false at once, so every control that asks first
//! (Home all, Motors off, Stop, Level bed, deletes) silently does nothing.
//!
//! `install` puts a small delegate in front of Tauri's: it answers the three
//! JavaScript panels with an NSAlert and forwards every other delegate message
//! (file pickers, camera permission, new windows) to Tauri's delegate unchanged.

use objc2::rc::Retained;
use objc2::runtime::{AnyObject, Bool, NSObject, NSObjectProtocol, ProtocolObject, Sel};
use objc2::{define_class, msg_send, DefinedClass, MainThreadOnly};
use objc2_app_kit::{NSAlert, NSAlertFirstButtonReturn, NSTextField};
use objc2_foundation::{MainThreadMarker, NSPoint, NSRect, NSSize, NSString};
use objc2_web_kit::{WKFrameInfo, WKUIDelegate, WKWebView};

pub struct Ivars {
    inner: Option<Retained<ProtocolObject<dyn WKUIDelegate>>>,
}

define_class!(
    #[unsafe(super(NSObject))]
    #[thread_kind = MainThreadOnly]
    #[ivars = Ivars]
    pub struct DialogDelegate;

    impl DialogDelegate {
        #[unsafe(method(respondsToSelector:))]
        fn responds_to_selector(&self, sel: Sel) -> Bool {
            let own: Bool = unsafe { msg_send![super(self), respondsToSelector: sel] };
            if own.as_bool() {
                return own;
            }
            match &self.ivars().inner {
                Some(inner) => unsafe { msg_send![&**inner, respondsToSelector: sel] },
                None => Bool::NO,
            }
        }

        #[unsafe(method(forwardingTargetForSelector:))]
        fn forwarding_target(&self, _sel: Sel) -> *mut AnyObject {
            match &self.ivars().inner {
                Some(inner) => Retained::as_ptr(inner) as *mut AnyObject,
                None => std::ptr::null_mut(),
            }
        }
    }

    unsafe impl NSObjectProtocol for DialogDelegate {}

    unsafe impl WKUIDelegate for DialogDelegate {
        #[unsafe(method(webView:runJavaScriptAlertPanelWithMessage:initiatedByFrame:completionHandler:))]
        fn alert(
            &self,
            _webview: &WKWebView,
            message: &NSString,
            _frame: &WKFrameInfo,
            handler: &block2::Block<dyn Fn()>,
        ) {
            let alert = panel(self.mtm(), message, &["OK"]);
            alert.runModal();
            handler.call(());
        }

        #[unsafe(method(webView:runJavaScriptConfirmPanelWithMessage:initiatedByFrame:completionHandler:))]
        fn confirm(
            &self,
            _webview: &WKWebView,
            message: &NSString,
            _frame: &WKFrameInfo,
            handler: &block2::Block<dyn Fn(Bool)>,
        ) {
            let alert = panel(self.mtm(), message, &["OK", "Cancel"]);
            let ok = alert.runModal() == NSAlertFirstButtonReturn;
            handler.call((Bool::new(ok),));
        }

        #[unsafe(method(webView:runJavaScriptTextInputPanelWithPrompt:defaultText:initiatedByFrame:completionHandler:))]
        fn prompt(
            &self,
            _webview: &WKWebView,
            message: &NSString,
            default: Option<&NSString>,
            _frame: &WKFrameInfo,
            handler: &block2::Block<dyn Fn(*mut NSString)>,
        ) {
            let mtm = self.mtm();
            let alert = panel(mtm, message, &["OK", "Cancel"]);
            let frame = NSRect::new(NSPoint::new(0.0, 0.0), NSSize::new(300.0, 24.0));
            let field = NSTextField::initWithFrame(NSTextField::alloc(mtm), frame);
            if let Some(text) = default {
                field.setStringValue(text);
            }
            alert.setAccessoryView(Some(&field));
            alert.window().setInitialFirstResponder(Some(&field));
            if alert.runModal() == NSAlertFirstButtonReturn {
                let value = field.stringValue();
                handler.call((Retained::as_ptr(&value) as *mut NSString,));
            } else {
                handler.call((std::ptr::null_mut(),));
            }
        }
    }
);

/// An app-modal alert with the page's message and these buttons, first one default.
/// Cocoa gives a button titled Cancel the Escape key.
fn panel(mtm: MainThreadMarker, message: &NSString, buttons: &[&str]) -> Retained<NSAlert> {
    let alert = NSAlert::new(mtm);
    alert.setMessageText(&NSString::from_str("Unanchored"));
    alert.setInformativeText(message);
    for title in buttons {
        alert.addButtonWithTitle(&NSString::from_str(title));
    }
    alert
}

/// Put the dialog delegate in front of the web view's current UI delegate.
/// Call on the main thread, once, after the window is built.
pub fn install(webview: &WKWebView) {
    let Some(mtm) = MainThreadMarker::new() else { return };
    let inner = unsafe { webview.UIDelegate() };
    let delegate = mtm.alloc::<DialogDelegate>().set_ivars(Ivars { inner });
    let delegate: Retained<DialogDelegate> = unsafe { msg_send![super(delegate), init] };
    unsafe { webview.setUIDelegate(Some(ProtocolObject::from_ref(&*delegate))) };
    // The web view holds its UI delegate weakly. One window for the app's life,
    // so keep this delegate (and through it Tauri's) for good.
    std::mem::forget(delegate);
}
