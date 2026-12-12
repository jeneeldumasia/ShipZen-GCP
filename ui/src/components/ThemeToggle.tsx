"use client";

import * as React from "react";
import { Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";

const subscribeNever = () => () => {};

export function ThemeToggle() {
  const { setTheme, resolvedTheme } = useTheme();
  // False during server rendering and hydration, true after: avoids a
  // hydration mismatch, since the theme is only known in the browser.
  const mounted = React.useSyncExternalStore(subscribeNever, () => true, () => false);
  
  if (!mounted) {
    return <div className="h-8 w-[60px] rounded-full bg-canvas-raised animate-pulse" />;
  }

  const isDark = resolvedTheme === "dark";

  return (
    <button
      onClick={() => setTheme(isDark ? "light" : "dark")}
      className="group relative flex h-8 w-[60px] items-center rounded-full bg-canvas-raised border border-canvas-border transition-colors hover:border-brand/50"
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
      title={isDark ? "Switch to light mode" : "Switch to dark mode"}
    >
      <div 
        className={`absolute left-0.5 flex h-6 w-6 items-center justify-center rounded-full bg-canvas-card shadow transition-transform duration-500 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${isDark ? "translate-x-0" : "translate-x-7"}`}
      >
        <Moon 
          size={13} 
          className={`absolute text-text-primary transition-all duration-500 ${isDark ? "scale-100 opacity-100 rotate-0" : "scale-50 opacity-0 -rotate-90"}`} 
        />
        <Sun 
          size={13} 
          className={`absolute text-text-primary transition-all duration-500 ${isDark ? "scale-50 opacity-0 rotate-90" : "scale-100 opacity-100 rotate-0"}`} 
        />
      </div>
      <div className="absolute inset-0 flex items-center justify-between px-2 pointer-events-none">
        <Moon size={12} className={`text-text-secondary transition-opacity duration-300 ${isDark ? "opacity-0" : "opacity-40"}`} />
        <Sun size={12} className={`text-text-secondary transition-opacity duration-300 ${isDark ? "opacity-40" : "opacity-0"}`} />
      </div>
    </button>
  );
}
