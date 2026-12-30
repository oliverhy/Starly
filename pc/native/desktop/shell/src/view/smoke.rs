//! Hidden native-controls smoke test. Uses no production window class, taskbar,
//! modal prompt, global clipboard, network service or startup configuration.
use super::panels::*;
use super::*;
use windows_sys::Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_APARTMENTTHREADED};

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe {
            CoUninitialize();
        }
    }
}
struct Hidden(HWND);
impl Drop for Hidden {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}

fn validate(view: &View) {
    let mut rectangles = Vec::<(usize, RECT)>::new();
    let mut base = RECT::default();
    unsafe {
        assert_eq!(IsWindowVisible(view.window), 0);
        assert_ne!(GetWindowRect(view.window, &mut base), 0);
        assert!(!view.tray);
        for (&id, &child) in &view.all {
            let mut rect = RECT::default();
            assert_ne!(GetWindowRect(child, &mut rect), 0);
            assert!(
                rect.left >= base.left
                    && rect.right <= base.right
                    && rect.top >= base.top
                    && rect.bottom <= base.bottom,
                "dpi {}: child {id} not in window",
                view.dpi
            );
            assert!(rect.left < rect.right && rect.top < rect.bottom);
            for (other, area) in &rectangles {
                assert!(
                    rect.left >= area.right
                        || rect.right <= area.left
                        || rect.top >= area.bottom
                        || rect.bottom <= area.top,
                    "dpi {}: {id} overlaps {other}",
                    view.dpi
                );
            }
            rectangles.push((id, rect));
        }
    }
}
fn click(view: &mut View, id: usize) {
    let handle = view.get(id);
    assert!(!handle.is_null(), "no button {id}");
    assert_eq!(view.message(WM_COMMAND, id, handle as isize), Some(0));
    validate(view);
}

#[test]
fn hidden_sta_three_scales_actions_and_bounds() {
    std::thread::spawn(||{
        // SAFETY: exclusive test thread owns all handles and the COM apartment.
        assert!(unsafe{CoInitializeEx(null(),COINIT_APARTMENTTHREADED as u32)}>=0);
        let _apt=Apartment;
        for dpi in [96,144,192]{
            let window=Hidden(unsafe{CreateWindowExW(0,w!("STATIC"),w!("Starly test"),WS_POPUP,0,0,
                X*dpi/96,Y*dpi/96,null_mut(),null_mut(),GetModuleHandleW(null()),null())});
            assert!(!window.0.is_null());
            let root=tempfile::tempdir().unwrap();
            let state=Arc::new(Mutex::new(json!({
                "host":"127.0.0.1","port":8766,"pairingPort":8765,"computer":"Demo",
                "pairingCode":"000111","pairingUri":"starly://pair?host=127.0.0.1&port=8766&token=test",
                "gatewayConnected":true,"gatewayUrl":"wss://example.invalid/ws",
                "nativeQuestionsEnabled":true,"questionStatus":"已开启",
                "devices":[{"deviceId":"phone-test","name":"测试手机","online":true,"lan":true}]
            })));
            let src=state.clone();
            let (console,feed,mut commands)=channels(root.path(),Arc::new(move||src.lock().unwrap().clone()));
            let icon=tray_icon();
            assert!(!icon.is_null());
            let mut view=View::new(window.0,icon,console,dpi);
            view.build();
            validate(&view);
            assert_eq!(view.read(QUESTION_STATE),"已开启");
            view.send(QUESTIONS,BM_SETCHECK,BST_UNCHECKED as usize,0);
            click(&mut view,QUESTIONS);
            assert_eq!(commands.try_recv().unwrap(),json!({"type":"set_questions","enabled":false}));
            state.lock().unwrap()["questionStatus"]=json!("已关闭");
            state.lock().unwrap()["nativeQuestionsEnabled"]=json!(false);
            view.snapshot=(view.admin.snapshot)();
            view.update_labels();
            assert_eq!(view.read(QUESTION_STATE),"已关闭");
            click(&mut view,DSH);
            click(&mut view,CANCEL);
            click(&mut view,101);
            assert_eq!(view.read(CODE),"000 111");
            click(&mut view,CODE_QR);
            assert!(view.matrix.is_some());
            click(&mut view,CODE_NEXT);
            assert_eq!(commands.try_recv().unwrap()["type"],"rotate_code");
            click(&mut view,102);
            assert!(!view.lan_visible);
            assert!(view.matrix.is_none());
            click(&mut view,PUBLIC_CREATE);
            assert_eq!(commands.try_recv().unwrap()["type"],"gateway_pairing_create");
            click(&mut view,GW_EDIT);
            assert_eq!(view.read(TOKEN),"");
            click(&mut view,CANCEL);
            click(&mut view,103);
            view.send(LIST,LB_SETCURSEL,0,0);
            view.message(WM_COMMAND,LIST|((LBN_SELCHANGE as usize)<<16),view.get(LIST) as isize);
            assert_eq!(view.selected,"phone-test");
            click(&mut view,RENAME);
            view.text(VALUE,"测试 2");
            click(&mut view,SAVE);
            assert_eq!(commands.try_recv().unwrap(),json!({"type":"rename_phone","deviceId":"phone-test","name":"测试 2"}));
            feed.event(json!({"type":"gateway_disconnected"}));
            view.refresh(false);
            click(&mut view,104);
            click(&mut view,100);
            click(&mut view,EXIT);
            assert_eq!(commands.try_recv().unwrap()["type"],"request_exit");
            assert!(commands.try_recv().is_err());
            drop(window);
            drop(view);
        }
    }).join().unwrap();
}
