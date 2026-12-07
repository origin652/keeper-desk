#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn pick_local_port() -> u16 {
    if let Ok(listener) = TcpListener::bind(("127.0.0.1", 8765)) {
        drop(listener);
        return 8765;
    }
    if let Ok(listener) = TcpListener::bind(("127.0.0.1", 0)) {
        if let Ok(addr) = listener.local_addr() {
            return addr.port();
        }
    }
    8765
}

fn standard_data_dir() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        if let Ok(appdata) = std::env::var("APPDATA") {
            return PathBuf::from(appdata).join("KeeperDesk");
        }
        if let Ok(profile) = std::env::var("USERPROFILE") {
            return PathBuf::from(profile)
                .join("AppData")
                .join("Roaming")
                .join("KeeperDesk");
        }
    }
    #[cfg(target_os = "macos")]
    {
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home)
                .join("Library")
                .join("Application Support")
                .join("KeeperDesk");
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        if let Ok(xdg) = std::env::var("XDG_DATA_HOME") {
            return PathBuf::from(xdg).join("keeper-desk");
        }
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home)
                .join(".local")
                .join("share")
                .join("keeper-desk");
        }
    }
    PathBuf::from("KeeperDeskData")
}

fn locate_sidecar_binary() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;

    #[cfg(target_os = "windows")]
    let candidates = [
        dir.join("keeper-backend.exe"),
        dir.join("binaries").join("keeper-backend.exe"),
    ];

    #[cfg(not(target_os = "windows"))]
    let candidates = [
        dir.join("keeper-backend"),
        dir.join("binaries").join("keeper-backend"),
    ];

    for c in candidates {
        if c.is_file() {
            return Some(c);
        }
    }

    // Fallback: scan directory for `keeper-backend-*` (dev mode)
    for scan_dir in [dir.to_path_buf(), dir.join("binaries")] {
        if let Ok(entries) = std::fs::read_dir(scan_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("keeper-backend") && entry.path().is_file() {
                    return Some(entry.path());
                }
            }
        }
    }
    None
}

fn wait_for_backend(port: u16, max_wait: Duration) {
    let start = Instant::now();
    while start.elapsed() < max_wait {
        if std::net::TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return;
        }
        std::thread::sleep(Duration::from_millis(120));
    }
}

fn spawn_sidecar(port: u16, data_dir: &PathBuf) -> Option<Child> {
    let bin = locate_sidecar_binary()?;
    let _ = std::fs::create_dir_all(data_dir);

    let mut cmd = Command::new(bin);
    cmd.args([
        "--host",
        "127.0.0.1",
        "--port",
        &port.to_string(),
        "--data-dir",
        &data_dir.to_string_lossy(),
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::null())
    .stderr(Stdio::null());

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    cmd.spawn().ok()
}

#[tauri::command]
async fn close_module_download_window(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(win) = app.get_webview_window("module-download") {
        let _ = win.close();
    }
    Ok(())
}

#[tauri::command]
async fn open_external_url(url: String) -> Result<(), String> {
    let parsed: tauri::Url = url
        .trim()
        .parse()
        .map_err(|e| format!("无效的链接：{e}"))?;
    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err("仅支持 http/https 链接".into());
    }
    let url_str = parsed.to_string();
    #[cfg(target_os = "windows")]
    {
        let mut cmd = Command::new("cmd");
        cmd.args(["/C", "start", "", &url_str])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW);
        cmd.spawn().map_err(|e| format!("无法打开默认浏览器：{e}"))?;
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg(&url_str)
            .spawn()
            .map_err(|e| format!("无法打开默认浏览器：{e}"))?;
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open")
            .arg(&url_str)
            .spawn()
            .map_err(|e| format!("无法打开默认浏览器：{e}"))?;
    }
    Ok(())
}

#[tauri::command]
async fn open_module_download_window(
    app: tauri::AppHandle,
    url: String,
    title: String,
    target_dir: String,
) -> Result<String, String> {
    let parsed_url: tauri::Url = url
        .trim()
        .parse()
        .map_err(|e| format!("无效的下载链接：{e}"))?;
    let scheme = parsed_url.scheme();
    if scheme != "http" && scheme != "https" {
        return Err("仅支持 http/https 下载链接".into());
    }

    let dest_dir = PathBuf::from(target_dir.trim());
    std::fs::create_dir_all(&dest_dir).map_err(|e| format!("创建下载目录失败：{e}"))?;
    let done_marker = dest_dir.join("_download_done.json");
    let _ = std::fs::remove_file(&done_marker);

    if let Some(existing) = app.get_webview_window("module-download") {
        let _ = existing.close();
        std::thread::sleep(Duration::from_millis(120));
    }

    let win_title = if title.trim().is_empty() {
        "下载魔都 CoC 模组（下载完成后将自动关闭）".to_string()
    } else {
        format!("下载魔都 CoC 模组 · {}（下载完成后将自动关闭）", title.trim())
    };

    let dest_for_cb = dest_dir.clone();
    let marker_for_cb = done_marker.clone();
    let app_for_new_win = app.clone();

    // Standard Chrome Desktop UA + clean incognito jar + native on_new_window redirect so
    // target="_blank" download links (e.g. Lanzou's iframe buttons) navigate inside this
    // monitored popup window and trigger on_download cleanly without injecting any JS.
    let mut builder = WebviewWindowBuilder::new(
        &app,
        "module-download",
        WebviewUrl::External(parsed_url),
    )
    .title(&win_title)
    .inner_size(1040.0, 740.0)
    .center()
    .incognito(true)
    .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    .on_new_window(move |new_url, _features| {
        if let Some(win) = app_for_new_win.get_webview_window("module-download") {
            let _ = win.navigate(new_url);
        }
        NewWindowResponse::Deny
    })
    .on_download(move |webview, event| {
        match event {
            DownloadEvent::Requested { url: _, destination } => {
                let fname = destination
                    .file_name()
                    .and_then(|n| n.to_str())
                    .map(|s| s.to_string())
                    .filter(|s| !s.trim().is_empty())
                    .unwrap_or_else(|| "module_download.bin".to_string());
                *destination = dest_for_cb.join(fname);
                true
            }
            DownloadEvent::Finished {
                url: _,
                path,
                success,
            } => {
                if success {
                    if let Some(saved_path) = path {
                        let fname = saved_path
                            .file_name()
                            .and_then(|n| n.to_str())
                            .unwrap_or("")
                            .to_string();
                        let payload = serde_json::json!({
                            "path": saved_path.to_string_lossy().to_string(),
                            "fileName": fname,
                        });
                        let tmp_marker = dest_for_cb.join("_download_done.tmp");
                        if std::fs::write(&tmp_marker, payload.to_string()).is_ok() {
                            let _ = std::fs::rename(&tmp_marker, &marker_for_cb);
                        }
                        let win = webview.window();
                        std::thread::spawn(move || {
                            std::thread::sleep(Duration::from_millis(120));
                            let _ = win.close();
                        });
                    }
                }
                true
            }
            _ => true,
        }
    });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone()).map_err(|e| e.to_string())?;
    }

    builder
        .build()
        .map_err(|e| format!("无法打开下载弹窗：{e}"))?;

    Ok(dest_dir.to_string_lossy().to_string())
}

fn main() {
    let port = pick_local_port();
    let data_dir = standard_data_dir();
    let sidecar_child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let sidecar_for_setup = Arc::clone(&sidecar_child);
    let sidecar_for_exit = Arc::clone(&sidecar_child);

    let app = tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            open_module_download_window,
            close_module_download_window,
            open_external_url
        ])
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .setup(move |app| {
            if let Some(child) = spawn_sidecar(port, &data_dir) {
                if let Ok(mut guard) = sidecar_for_setup.lock() {
                    *guard = Some(child);
                }
                wait_for_backend(port, Duration::from_secs(20));
            }

            let init_js = format!(
                "window.__KEEPER_API_BASE__ = 'http://127.0.0.1:{port}';"
            );

            let mut builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Keeper Desk · CoC 7e")
                .inner_size(1400.0, 900.0)
                .min_inner_size(1024.0, 680.0)
                .center()
                .initialization_script(&init_js);

            if let Some(icon) = app.default_window_icon() {
                builder = builder.icon(icon.clone())?;
            }

            builder.build()?;

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Failed to build Keeper Desk desktop app");

    app.run(move |_app_handle, event| {
        if let RunEvent::Exit = event {
            if let Ok(mut guard) = sidecar_for_exit.lock() {
                if let Some(mut child) = guard.take() {
                    let pid = child.id();
                    #[cfg(windows)]
                    {
                        let mut tk = Command::new("taskkill");
                        tk.args(["/F", "/T", "/PID", &pid.to_string()])
                            .stdin(Stdio::null())
                            .stdout(Stdio::null())
                            .stderr(Stdio::null())
                            .creation_flags(CREATE_NO_WINDOW);
                        let _ = tk.status();
                    }
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
        }
    });
}
