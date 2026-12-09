#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    env,
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::Duration,
};
use tauri::{Manager, State, Url, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};

#[derive(Default)]
struct Backend(Mutex<Option<CommandChild>>);

fn stop_backend(state: State<'_, Backend>) {
    if let Some(child) = state.0.lock().unwrap().take() {
        let _ = child.kill();
    }
}

fn log(path: &Path, message: &str) {
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(file, "{message}");
    }
}

fn data_dir(app: &tauri::App) -> PathBuf {
    if let Some(path) = env::var_os("ROADSCOPE_DATA_DIR").map(PathBuf::from) {
        if path.is_absolute() {
            return path;
        }
    }
    app.path()
        .local_data_dir()
        .unwrap_or_else(|_| env::temp_dir())
        .join("RoadScope")
        .join("data")
}

fn show_error(window: &WebviewWindow, mut startup: Url, log_path: &Path, reason: &str) {
    startup.query_pairs_mut()
        .clear()
        .append_pair("failed", reason)
        .append_pair("log", &log_path.to_string_lossy());
    let _ = window.navigate(startup);
}

fn connection_url(line: &[u8]) -> Option<Url> {
    let message: serde_json::Value = serde_json::from_slice(line).ok()?;
    let url = Url::parse(message.get("url")?.as_str()?).ok()?;
    let token = url.fragment()?;
    (url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port().is_some()
        && url.path() == "/"
        && url.query().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && token.len() == 43
        && token.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-'))
    .then_some(url)
}

fn launch_backend(app: &tauri::App, window: WebviewWindow) {
    let startup = Url::parse("http://tauri.localhost/startup.html").unwrap();
    let data = data_dir(app);
    let log_path = data.join("startup.log");
    let spawn = || -> Result<_, Box<dyn std::error::Error>> {
        fs::create_dir_all(&data)?;
        log(&log_path, "RoadScope: starting bundled backend");
        let payload = app.path().resource_dir()?.join("sidecar");
        let python = env::var_os("ROADSCOPE_PYTHON")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| payload.join("runtime").join("python.exe"));
        if !python.is_absolute() || !python.is_file() {
            return Err(format!("Python executable not found at {}", python.display()).into());
        }
        Ok(app.shell().command(python)
            .current_dir(payload)
            .env("YOLO_CONFIG_DIR", data.join("ultralytics"))
            .set_process_group(true)
            .kill_on_drop(true)
            .args(["-E", "-s", "-X", "utf8", "-m", "backend.app.server", "--sidecar", "--data"])
            .arg(data.as_os_str())
            .spawn()?)
    };

    let (mut events, child) = match spawn() {
        Ok(result) => result,
        Err(error) => {
            log(&log_path, &format!("Backend launch failed: {error}"));
            show_error(&window, startup, &log_path, "spawn");
            return;
        }
    };
    *app.state::<Backend>().0.lock().unwrap() = Some(child);
    let app_handle = app.handle().clone();

    tauri::async_runtime::spawn(async move {
        let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
        let mut announced = false;
        let reason = loop {
            let event = if announced {
                events.recv().await
            } else {
                match tokio::time::timeout_at(deadline, events.recv()).await {
                    Ok(event) => event,
                    Err(_) => {
                        log(&log_path, "Backend did not announce its address within 30 seconds");
                        break "timeout";
                    }
                }
            };
            match event {
                Some(CommandEvent::Stdout(line)) if !announced => {
                    if let Some(endpoint) = connection_url(&line) {
                        let mut ready_page = startup.clone();
                        ready_page.query_pairs_mut().append_pair("log", &log_path.to_string_lossy());
                        ready_page.set_fragment(Some(endpoint.as_str()));
                        if let Err(error) = window.navigate(ready_page) {
                            log(&log_path, &format!("Could not open the embedded startup page: {error}"));
                            break "window";
                        }
                        announced = true;
                        log(&log_path, "Backend address received. Checking the API from WebView2.");
                    }
                }
                Some(CommandEvent::Stderr(line)) => log(&log_path, String::from_utf8_lossy(&line).trim_end()),
                Some(CommandEvent::Error(error)) => {
                    log(&log_path, &format!("Backend process error: {error}"));
                    break "exited";
                }
                Some(CommandEvent::Terminated(status)) => {
                    log(&log_path, &format!("Backend exited: {status:?}"));
                    break "exited";
                }
                None => break "exited",
                _ => {}
            }
        };
        stop_backend(app_handle.state());
        show_error(&window, startup, &log_path, reason);
    });
}

fn main() {
    let result = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(Backend::default())
        .setup(|app| {
            let config = &app.config().app.windows[0];
            match WebviewWindowBuilder::from_config(app, config).and_then(|builder| builder.build()) {
                Ok(window) => launch_backend(app, window),
                Err(error) => {
                    show_native_error(&format!(
                        "Не удалось открыть окно RoadScope. Проверьте установку WebView2.\n\n{error}"
                    ));
                    app.handle().exit(1);
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" && matches!(event, WindowEvent::Destroyed) {
                stop_backend(window.state());
            }
        })
        .build(tauri::generate_context!());
    match result {
        Ok(app) => app.run(|handle, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                stop_backend(handle.state());
            }
        }),
        Err(error) => {
            show_native_error(&format!("Не удалось открыть RoadScope.\n\n{error}"));
            std::process::exit(1);
        }
    }
}

#[cfg(windows)]
fn show_native_error(message: &str) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, MB_OK};
    let text: Vec<u16> = message.encode_utf16().chain([0]).collect();
    let title: Vec<u16> = "RoadScope".encode_utf16().chain([0]).collect();
    unsafe {
        MessageBoxW(std::ptr::null_mut(), text.as_ptr(), title.as_ptr(), MB_OK | MB_ICONERROR);
    }
}

#[cfg(not(windows))]
fn show_native_error(message: &str) {
    eprintln!("{message}");
}
