// The console's theme, chosen in Settings under Preferences and kept in this browser. /console-theme.js
// applies it, before the page is first drawn and again whenever it changes here or in another tab.

import { useState } from "react";
import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";

type Theme = "system" | "light" | "dark";
const KEY = "oa_console_theme"; // also in public/console-theme.js

const THEMES: [Theme, string, LucideIcon][] = [
  ["system", "System", Monitor],
  ["light", "Light", Sun],
  ["dark", "Dark", Moon],
];

function chosen(): Theme {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function ThemeSettings() {
  const [theme, setTheme] = useState<Theme>(chosen);
  function choose(value: Theme) {
    setTheme(value);
    try {
      if (value === "system") localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, value);
    } catch {
      /* storage unavailable: the choice lasts until the page is reloaded */
    }
    window.dispatchEvent(new CustomEvent("oa-theme", { detail: value }));
  }
  return (
    <fieldset className="card theme-card">
      <legend className="sr-only">Theme</legend>
      <div>
        <h2 aria-hidden="true">Theme</h2>
        <p className="fine">System follows your device. Saved in this browser.</p>
      </div>
      <div className="segmented">
        {THEMES.map(([value, label, Icon]) => (
          <label key={value}>
            <input type="radio" name="theme" value={value} checked={theme === value} onChange={() => choose(value)} />
            <span>
              <Icon size={15} strokeWidth={1.8} aria-hidden="true" />
              {label}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
