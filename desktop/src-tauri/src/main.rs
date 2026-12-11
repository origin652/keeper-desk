#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::image::Image;
use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{Emitter, Manager, RunEvent, Theme, WebviewUrl, WebviewWindowBuilder};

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

fn point_in_k_emblem(px: f32, py: f32) -> bool {
    const POLY: [(f32, f32); 11] = [
        (72.0, 58.0),
        (96.0, 58.0),
        (96.0, 121.0),
        (156.0, 58.0),
        (186.0, 58.0),
        (122.0, 125.0),
        (190.0, 198.0),
        (158.0, 198.0),
        (96.0, 131.0),
        (96.0, 198.0),
        (72.0, 198.0),
    ];
    let mut inside = false;
    let mut j = POLY.len() - 1;
    for i in 0..POLY.len() {
        let (xi, yi) = POLY[i];
        let (xj, yj) = POLY[j];
        let intersects = ((yi > py) != (yj > py))
            && (px < (xj - xi) * (py - yi) / (yj - yi) + xi);
        if intersects {
            inside = !inside;
        }
        j = i;
    }
    inside
}

fn render_theme_icon_rgba(size: u32, is_light: bool) -> Vec<u8> {
    let mut buf = vec![0u8; (size * size * 4) as usize];
    let scale = 256.0 / (size as f32);
    // Exact rounded rect in 256x256 space: rect(6..250, 6..250, rx=52), stroke=6 (outer 3..253)
    let half_inner = 122.0_f32;
    let rx = 52.0_f32;
    let stroke_half = 3.0_f32;

    for y in 0..size {
        for x in 0..size {
            let mut r_acc = 0.0_f32;
            let mut g_acc = 0.0_f32;
            let mut b_acc = 0.0_f32;
            let mut a_acc = 0.0_f32;

            // 2x2 supersampling for crisp anti-aliased curves and diagonals
            for sy in 0..2 {
                for sx in 0..2 {
                    let px = (x as f32 + (sx as f32 + 0.5) * 0.5) * scale;
                    let py = (y as f32 + (sy as f32 + 0.5) * 0.5) * scale;
                    let qx = (px - 128.0).abs() - (half_inner - rx);
                    let qy = (py - 128.0).abs() - (half_inner - rx);
                    let sdf = qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - rx;
                    if sdf > stroke_half {
                        continue;
                    }
                    let (sr, sg, sb) = if sdf > -stroke_half {
                        if is_light {
                            (214.0, 200.0, 176.0) // #d6c8b0
                        } else {
                            (56.0, 60.0, 68.0) // #383c44
                        }
                    } else if point_in_k_emblem(px, py) {
                        if is_light {
                            (120.0, 87.0, 38.0) // #785726
                        } else {
                            (216.0, 195.0, 158.0) // #d8c39e
                        }
                    } else if is_light {
                        let t = ((py - 6.0) / 244.0).clamp(0.0, 1.0);
                        (
                            251.0 + (242.0 - 251.0) * t,
                            248.0 + (234.0 - 248.0) * t,
                            242.0 + (220.0 - 242.0) * t,
                        )
                    } else {
                        (27.0, 29.0, 33.0) // #1b1d21
                    };
                    r_acc += sr;
                    g_acc += sg;
                    b_acc += sb;
                    a_acc += 1.0;
                }
            }

            let idx = ((y * size + x) * 4) as usize;
            if a_acc > 0.0 {
                buf[idx] = (r_acc / a_acc).round().clamp(0.0, 255.0) as u8;
                buf[idx + 1] = (g_acc / a_acc).round().clamp(0.0, 255.0) as u8;
                buf[idx + 2] = (b_acc / a_acc).round().clamp(0.0, 255.0) as u8;
                buf[idx + 3] = ((a_acc / 4.0) * 255.0).round().clamp(0.0, 255.0) as u8;
            }
        }
    }
    buf
}

#[tauri::command]
async fn set_app_theme(app: tauri::AppHandle, theme: String) -> Result<(), String> {
    let is_light = theme.trim().eq_ignore_ascii_case("light");
    let rgba = render_theme_icon_rgba(128, is_light);
    let win_theme = if is_light { Theme::Light } else { Theme::Dark };

    for label in ["main", "module-download"] {
        if let Some(win) = app.get_webview_window(label) {
            let _ = win.set_theme(Some(win_theme));
            let icon = Image::new_owned(rgba.clone(), 128, 128);
            let _ = win.set_icon(icon);
        }
    }
    Ok(())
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

fn remote_module_download_root() -> PathBuf {
    std::env::temp_dir().join("keeper-desk-remote-dl")
}

#[tauri::command]
async fn open_module_download_window(
    app: tauri::AppHandle,
    url: String,
    title: String,
    target_dir: String,
    use_local_temp: Option<bool>,
    campaign_id: Option<String>,
) -> Result<String, String> {
    let parsed_url: tauri::Url = url
        .trim()
        .parse()
        .map_err(|e| format!("无效的下载链接：{e}"))?;
    let scheme = parsed_url.scheme();
    if scheme != "http" && scheme != "https" {
        return Err("仅支持 http/https 下载链接".into());
    }

    let is_remote_temp = use_local_temp.unwrap_or(false) || target_dir.trim().is_empty();
    let cid_str = campaign_id.unwrap_or_default();
    let dest_dir = if is_remote_temp {
        let safe_cid: String = cid_str
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
            .take(64)
            .collect();
        let folder = if safe_cid.is_empty() {
            "session".to_string()
        } else {
            safe_cid
        };
        let d = remote_module_download_root().join(folder);
        let _ = std::fs::remove_dir_all(&d);
        d
    } else {
        PathBuf::from(target_dir.trim())
    };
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
    let app_for_emit = app.clone();
    let cid_for_cb = cid_str;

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
                            "campaignId": cid_for_cb,
                            "path": saved_path.to_string_lossy().to_string(),
                            "fileName": fname,
                        });
                        if is_remote_temp {
                            let _ = app_for_emit.emit_to("main", "module-download-finished", payload);
                        } else {
                            let tmp_marker = dest_for_cb.join("_download_done.tmp");
                            if std::fs::write(&tmp_marker, payload.to_string()).is_ok() {
                                let _ = std::fs::rename(&tmp_marker, &marker_for_cb);
                            }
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

#[tauri::command]
async fn read_and_cleanup_remote_module_download(path: String) -> Result<tauri::ipc::Response, String> {
    let root = remote_module_download_root();
    let canon_root = std::fs::canonicalize(&root)
        .map_err(|_| "未找到本机临时下载目录".to_string())?;
    let canon_path = std::fs::canonicalize(PathBuf::from(path.trim()))
        .map_err(|e| format!("读取下载文件失败：{e}"))?;
    if !canon_path.starts_with(&canon_root) || !canon_path.is_file() {
        return Err("非法下载文件路径".into());
    }
    let meta = std::fs::metadata(&canon_path).map_err(|e| format!("读取文件属性失败：{e}"))?;
    if meta.len() == 0 {
        let _ = std::fs::remove_file(&canon_path);
        return Err("下载的文件为空".into());
    }
    if meta.len() > 50 * 1024 * 1024 {
        let _ = std::fs::remove_file(&canon_path);
        return Err("模组文件超过 50 MB 限制".into());
    }
    let bytes = std::fs::read(&canon_path).map_err(|e| format!("读取下载文件失败：{e}"))?;
    let _ = std::fs::remove_file(&canon_path);
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
async fn save_file_to_downloads(file_name: String, bytes: Vec<u8>) -> Result<String, String> {
    if bytes.is_empty() {
        return Err("导出文件内容为空".into());
    }
    if bytes.len() > 50 * 1024 * 1024 {
        return Err("导出文件超过 50 MB 限制".into());
    }
    let dl_dir = {
        #[cfg(target_os = "windows")]
        {
            std::env::var("USERPROFILE")
                .map(|p| PathBuf::from(p).join("Downloads"))
                .unwrap_or_else(|_| std::env::temp_dir())
        }
        #[cfg(not(target_os = "windows"))]
        {
            std::env::var("HOME")
                .map(|p| PathBuf::from(p).join("Downloads"))
                .unwrap_or_else(|_| std::env::temp_dir())
        }
    };
    std::fs::create_dir_all(&dl_dir).map_err(|e| format!("无法访问下载目录：{e}"))?;

    let raw_name = PathBuf::from(file_name.trim())
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("investigator.xlsx")
        .to_string();
    let cleaned: String = raw_name
        .chars()
        .filter(|c| !matches!(c, '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '\r' | '\n'))
        .collect();
    let safe_name = if cleaned.trim().is_empty() {
        "investigator.xlsx".to_string()
    } else {
        cleaned.trim().to_string()
    };

    let mut target = dl_dir.join(&safe_name);
    if target.exists() {
        let stem = PathBuf::from(&safe_name)
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("investigator")
            .to_string();
        let ext = PathBuf::from(&safe_name)
            .extension()
            .and_then(|s| s.to_str())
            .map(|e| format!(".{e}"))
            .unwrap_or_default();
        for n in 1..=999 {
            let cand = dl_dir.join(format!("{stem} ({n}){ext}"));
            if !cand.exists() {
                target = cand;
                break;
            }
        }
    }

    std::fs::write(&target, &bytes).map_err(|e| format!("保存文件失败：{e}"))?;
    Ok(target.to_string_lossy().to_string())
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
            read_and_cleanup_remote_module_download,
            save_file_to_downloads,
            close_module_download_window,
            open_external_url,
            set_app_theme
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
