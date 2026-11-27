//! Tauri move/resize notifications also arrive while the mouse is held. Windows reports the lifetime of a native
//! move/resize loop separately, including the dragged edges. Programmatic geometry changes never enter this loop.
use std::ffi::c_void;
use tauri::{Emitter, EventTarget, Window};

type Hwnd = *mut c_void;
type Subclass = unsafe extern "system" fn(Hwnd, u32, usize, isize, usize, usize) -> isize;

#[link(name = "comctl32")]
extern "system" {
    fn SetWindowSubclass(hwnd: Hwnd, proc: Subclass, id: usize, data: usize) -> i32;
    fn GetWindowSubclass(hwnd: Hwnd, proc: Subclass, id: usize, data: *mut usize) -> i32;
    fn RemoveWindowSubclass(hwnd: Hwnd, proc: Subclass, id: usize) -> i32;
    fn DefSubclassProc(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize;
}

#[link(name = "user32")]
extern "system" {
    fn GetAsyncKeyState(key: i32) -> i16;
}

const VK_MENU: i32 = 0x12; // Alt, on either side of the keyboard.
const WM_NCDESTROY: u32 = 0x0082;
const WM_SIZING: u32 = 0x0214;
const WM_MOVING: u32 = 0x0216;
const WM_ENTERSIZEMOVE: u32 = 0x0231;
const WM_EXITSIZEMOVE: u32 = 0x0232;

struct Drag {
    window: Window,
    gesture: &'static str,
}

impl Drag {
    fn emit(&self, state: &str) {
        let _ = self.window.emit_to(
            EventTarget::window(self.window.label()),
            "lp-native-drag",
            state,
        );
    }
}

unsafe extern "system" fn handle(
    hwnd: Hwnd,
    msg: u32,
    wparam: usize,
    lparam: isize,
    id: usize,
    data: usize,
) -> isize {
    let ptr = data as *mut Drag;
    match msg {
        WM_ENTERSIZEMOVE => {
            (*ptr).gesture = "cancel";
            (*ptr).emit("begin");
        }
        WM_MOVING => (*ptr).gesture = "move",
        WM_SIZING => {
            // WMSZ_LEFT through WMSZ_BOTTOMRIGHT, in Win32 order.
            let edges = ["cancel", "w", "e", "n", "nw", "ne", "s", "sw", "se"];
            (*ptr).gesture = edges.get(wparam).copied().unwrap_or("cancel");
        }
        WM_EXITSIZEMOVE => {
            let gesture = (*ptr).gesture;
            let state = if gesture != "cancel" && GetAsyncKeyState(VK_MENU) < 0 {
                "bypass"
            } else {
                gesture
            };
            (*ptr).emit(state);
        }
        WM_NCDESTROY => {
            RemoveWindowSubclass(hwnd, handle, id);
            drop(Box::from_raw(ptr));
        }
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wparam, lparam)
}

pub fn observe(window: Window) {
    if !window.label().starts_with("panel-lp-") {
        return;
    }
    let component = window.clone();
    let _ = window.run_on_main_thread(move || {
        let Ok(hwnd) = component.hwnd() else {
            return;
        };
        unsafe {
            let mut installed = 0;
            if GetWindowSubclass(hwnd.0, handle, 0, &mut installed) != 0 {
                return; // the webview reloaded
            }
            let data = Box::into_raw(Box::new(Drag {
                window: component,
                gesture: "cancel",
            }));
            if SetWindowSubclass(hwnd.0, handle, 0, data as usize) == 0 {
                drop(Box::from_raw(data));
            }
        }
    });
}
