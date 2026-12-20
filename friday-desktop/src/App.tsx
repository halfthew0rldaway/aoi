import * as React from "react";
import { DEFAULT_SETTINGS, desktopBridge } from "./lib/bridge";
import { IslandSurface } from "./surfaces/IslandSurface";
import { MascotSurface } from "./surfaces/MascotSurface";
import { SettingsSurface } from "./surfaces/SettingsSurface";
import type { DesktopSettings } from "./types";

export function App() {
  const [settings, setSettings] = React.useState<DesktopSettings>(DEFAULT_SETTINGS);

  const surface = React.useMemo(() => {
    const params = new URLSearchParams(window.location.search);
    const val = params.get("surface");
    if (val === "mascot") return "mascot";
    if (val === "settings") return "settings";
    return "island";
  }, []);

  React.useEffect(() => {
    void desktopBridge.getSettings().then(setSettings);
    let unlistenSettings = () => {};
    let unlistenMascot = () => {};
    void desktopBridge.listen<DesktopSettings>("settings-updated", setSettings).then((fn) => {
      unlistenSettings = fn;
    });
    void desktopBridge.listen<DesktopSettings>("mascot-state-changed", setSettings).then((fn) => {
      unlistenMascot = fn;
    });
    return () => {
      unlistenSettings();
      unlistenMascot();
    };
  }, []);

  const handleUpdateSettings = React.useCallback((next: DesktopSettings) => {
    setSettings(next);
    void desktopBridge.updateSettings(next);
  }, []);

  if (surface === "mascot") {
    return <MascotSurface settings={settings} />;
  }
  if (surface === "settings") {
    return <SettingsSurface settings={settings} onUpdateSettings={handleUpdateSettings} />;
  }
  return <IslandSurface settings={settings} onUpdateSettings={handleUpdateSettings} />;
}

export default App;
