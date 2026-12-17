// forge-thin-shell: the app is JSON; the library boots it.
// Dioxus is the only GUI backend, so this crate only names the bundle — every
// layout, data and live-update behaviour lives in `schemas_db/omnirank/` and
// the engine.
fn main() {
  forge::start("com.tcs.omnirank").expect("forge app failed");
}
