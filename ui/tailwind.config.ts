import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        // Every colour is an RGB channel triple in globals.css, so opacity
        // modifiers (bg-brand/10, border-canvas-border/60) work.
        sidebar: {
          bg:      "rgb(var(--sidebar-bg) / <alpha-value>)",
          border:  "rgb(var(--canvas-border) / <alpha-value>)",
          hover:   "rgb(var(--canvas-hover) / <alpha-value>)",
          active:  "rgb(var(--canvas-hover) / <alpha-value>)",
          text:    "rgb(var(--text-secondary) / <alpha-value>)",
          heading: "rgb(var(--text-primary) / <alpha-value>)",
        },
        canvas: {
          bg:     "rgb(var(--canvas-bg) / <alpha-value>)",
          card:   "rgb(var(--canvas-card) / <alpha-value>)",
          raised: "rgb(var(--canvas-raised) / <alpha-value>)",
          hover:  "rgb(var(--canvas-hover) / <alpha-value>)",
          border: "rgb(var(--canvas-border) / <alpha-value>)",
        },
        text: {
          primary:   "rgb(var(--text-primary) / <alpha-value>)",
          secondary: "rgb(var(--text-secondary) / <alpha-value>)",
          muted:     "rgb(var(--text-muted) / <alpha-value>)",
        },
        brand: {
          DEFAULT: "rgb(var(--brand) / <alpha-value>)",
          hover:   "rgb(var(--brand-hover) / <alpha-value>)",
          fg:      "rgb(var(--brand-fg) / <alpha-value>)",
          light:   "rgb(var(--brand) / 0.12)",
          muted:   "rgb(var(--brand) / 0.6)",
        },
        status: {
          running:     "#10b981",
          building:    "#3b82f6",
          queued:      "#94a3b8",
          failed:      "#ef4444",
          terminating: "#f97316",
          retry:       "#f59e0b",
          dlq:         "#dc2626",
          verifying:   "#8b5cf6",
          deploying:   "#06b6d4",
        },
      },
      fontFamily: {
        sans: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        display: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        serif: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-geist-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      boxShadow: {
        card:  "0 1px 2px rgba(0, 0, 0, 0.04), 0 1px 3px rgba(0, 0, 0, 0.04)",
        "card-hover": "0 8px 24px -8px rgba(0, 0, 0, 0.18)",
        glow:  "0 0 0 1px rgb(var(--brand) / 0.35), 0 8px 24px -6px rgb(var(--brand) / 0.35)",
      },
      animation: {
        "pulse-slow": "pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite",
        "slide-in":   "slideIn 0.3s cubic-bezier(0.16, 1, 0.3, 1)",
        "fade-in":    "fadeIn 0.4s ease-out",
        "float":      "float 6s ease-in-out infinite",
        "mesh-shift": "meshShift 15s ease-in-out infinite alternate",
        "blob":       "blob 7s infinite",
        "indeterminate": "indeterminate 1.5s infinite linear",
      },
      keyframes: {
        slideIn: {
          "0%":   { transform: "translateY(10px)", opacity: "0" },
          "100%": { transform: "translateY(0)",    opacity: "1" },
        },
        fadeIn: {
          "0%":   { opacity: "0" },
          "100%": { opacity: "1" },
        },
        float: {
          "0%, 100%": { transform: "translateY(0)" },
          "50%":      { transform: "translateY(-5px)" },
        },
        meshShift: {
          "0%": { backgroundPosition: "0% 50%" },
          "100%": { backgroundPosition: "100% 50%" },
        },
        blob: {
          "0%": { transform: "translate(0px, 0px) scale(1)" },
          "33%": { transform: "translate(30px, -50px) scale(1.1)" },
          "66%": { transform: "translate(-20px, 20px) scale(0.9)" },
          "100%": { transform: "translate(0px, 0px) scale(1)" },
        }
      },
    },
  },
  plugins: [],
};

export default config;
