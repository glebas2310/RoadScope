#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;
use tauri::{Manager, State, Url, WindowEvent};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};

struct Backend(Mutex<Option<CommandChild>>);

fn stop_backend(state: State<'_, Backend>) {
    if let Ok(mut child) = state.0.lock() {
        if let Some(process) = child.take() {
            let _ = process.kill();
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(Backend(Mutex::new(None)))
        .setup(|app| {
            let Some(window) = app.get_webview_window("main") else {
                return Ok(());
            };
            let data = app.path().app_local_data_dir()?;
            let data_arg = data.to_string_lossy().into_owned();
            let (mut events, child) = app.shell().sidecar("roadscope-backend")?
                .env("YOLO_CONFIG_DIR", data.join("ultralytics").to_string_lossy().into_owned())
                .args(["--data", data_arg.as_str()])
                .spawn()?;
            *app.state::<Backend>().0.lock().unwrap() = Some(child);
            let startup_url = window.url().ok();
            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut started = false;
                let mut output = Vec::new();
                while let Some(event) = events.recv().await {
                    match event {
                        CommandEvent::Stdout(line) if !started => {
                            output.extend_from_slice(&line);
                            if output.len() > 4096 {
                                break;
                            }
                            let Ok(message) = serde_json::from_slice::<serde_json::Value>(&output) else {
                                continue;
                            };
                            let Some(url) = message.get("url").and_then(|value| value.as_str()) else {
                                break;
                            };
                            let Ok(url) = Url::parse(url) else {
                                break;
                            };
                            if url.scheme() != "http" || url.host_str() != Some("127.0.0.1") || url.port().is_none() {
                                break;
                            }
                            started = window.navigate(url).is_ok();
                        }
                        CommandEvent::Terminated(_) => break,
                        _ => {}
                    }
                }
                stop_backend(app_handle.state());
                if let Some(mut url) = startup_url {
                    url.set_query(Some("failed=1"));
                    let _ = window.navigate(url);
                }
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" && matches!(event, WindowEvent::Destroyed) {
                stop_backend(window.state());
            }
        })
        .build(tauri::generate_context!())
        .expect("RoadScope could not start");
    app.run(|handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            stop_backend(handle.state());
        }
    });
}
