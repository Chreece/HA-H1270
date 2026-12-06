// H1270 Studio compatibility loader.
// Every historical resource URL resolves the current versioned module.
(async () => {
  try {
    const manifestUrl = `/govee_light_local/h1270-studio-version.json?_=${Date.now()}`;
    const response = await fetch(manifestUrl, {cache: "no-store", credentials: "same-origin"});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const manifest = await response.json();
    if (!manifest?.module) throw new Error("Studio version manifest has no module");
    const moduleUrl = `/govee_light_local/${manifest.module}?v=${encodeURIComponent(manifest.version || Date.now())}`;
    await import(moduleUrl);
  } catch (err) {
    console.error("H1270 Studio loader failed", err);
  }
})();
