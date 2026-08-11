# Fas 1 — Fedora-bygge

Läs `README.md` i den här katalogen först om du inte redan gjort det.

`src-tauri/tauri.conf.json` har `"targets": ["msi", "nsis"]`, alltså Windowsinstallatörer,
så `tauri build` producerar ingenting körbart här. Byt till `["deb", "rpm", "appimage"]` och
ta bort `.icns` ur bundle-listan.

Skriv `scripts/fedora-setup.sh` som installerar byggberoendena (webkit2gtk4.1-devel,
gtk3-devel, libsoup3-devel, javascriptcoregtk4.1-devel, librsvg2-devel, rpm-build) och
kontrollerar Rust- och Node-versioner mot vad Tauri v2 kräver.

WebKitGTK ritar ofta ett tomt fönster på Wayland med NVIDIA-drivrutin. Lägg
`WEBKIT_DISABLE_DMABUF_RENDERER=1` i ett dev-skript i repot i stället för i min shellprofil,
så att åtgärden följer med projektet.

`panic = "abort"` i release-profilen i `src-tauri/Cargo.toml` krockar med enhetstesterna i
`src-tauri/src/lib.rs`. Lös det så att `cargo test` fungerar.

## Klart när

`npm run tauri:dev` startar med synligt fönster, och `npm run tauri:build` ger en rpm som
installeras.
