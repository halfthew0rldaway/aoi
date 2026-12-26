import * as React from "react";
import { DEFAULT_SETTINGS, desktopBridge } from "./lib/bridge";
import { shouldAcceptCanonicalSnapshot } from "./lib/canonicalStore";
import { DesktopWorkspaceSurface } from "./surfaces/DesktopWorkspaceSurface";
import { IslandSurface } from "./surfaces/IslandSurface";
import { MascotSurface } from "./surfaces/MascotSurface";
import { SettingsSurface } from "./surfaces/SettingsSurface";
import type { CanonicalDesktopSnapshot, DesktopSettings, OverlayPolicyState } from "./types";

export function App() {
  const [settings, setSettings] = React.useState<DesktopSettings>(DEFAULT_SETTINGS);
  const [overlay, setOverlay] = React.useState<OverlayPolicyState | null>(null);
  const revRef = React.useRef(0);

  const surface = React.useMemo(() => {
    const params = new URLSearchParams(window.location.search);
    const val = params.get("surface");
    if (val === "mascot") return "mascot";
    if (val === "settings") return "settings";
    if (val === "workspace") return "workspace";
    return "island";
  }, []);

  const applySnapshot = React.useCallback((snap: CanonicalDesktopSnapshot) => {
    if (!shouldAcceptCanonicalSnapshot(revRef.current, snap)) {
      return;
    }
    revRef.current = snap.revision;
    setSettings(snap.settings);
    setOverlay(snap.overlay);
  }, []);

  React.useEffect(() => {
    const hydrate = () => {
      void desktopBridge
        .getCanonicalState()
        .then(applySnapshot)
        .catch(() => {
          void desktopBridge.getSettings().then(setSettings).catch(() => {});
        });
    };
    hydrate();
    let unlistenCanonical = () => {};
    let unlistenMascot = () => {};
    void desktopBridge
      .listen<CanonicalDesktopSnapshot>("canonical-state-changed", applySnapshot)
      .then((fn) => {
        unlistenCanonical = fn;
      });
    void desktopBridge
      .listen<DesktopSettings>("mascot-state-changed", (next) => {
        setSettings((prev) => ({ ...prev, mascotDetached: next.mascotDetached, mascotX: next.mascotX, mascotY: next.mascotY }));
      })
      .then((fn) => {
        unlistenMascot = fn;
      });
    const onFocus = () => hydrate();
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      unlistenCanonical();
      unlistenMascot();
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [applySnapshot]);

  // Wait for backend confirmation before claiming state changed (never lie on write error!)
  const handleUpdateSettings = React.useCallback((next: DesktopSettings) => {
    void desktopBridge
      .updateSettings(next)
      .then((confirmed) => {
        setSettings(confirmed);
      })
      .catch(() => {
        // Rehydrate canonical backend state on failure
        void desktopBridge.getCanonicalState().then(applySnapshot).catch(() => {});
      });
  }, [applySnapshot]);

  if (surface === "mascot") {
    return <MascotSurface settings={settings} />;
  }
  if (surface === "settings") {
    return <SettingsSurface settings={settings} onUpdateSettings={handleUpdateSettings} canonicalOverlay={overlay} />;
  }
  if (surface === "workspace") {
    return <DesktopWorkspaceSurface settings={settings} />;
  }
  return <IslandSurface settings={settings} onUpdateSettings={handleUpdateSettings} canonicalOverlay={overlay} />;
}

export default App;
