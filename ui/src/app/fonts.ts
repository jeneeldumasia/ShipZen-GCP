import { Geist, JetBrains_Mono, Playfair_Display, Syne } from "next/font/google";

// The UI's typefaces: Geist for text, Syne for display headings, Playfair
// Display for the italic serif lines, JetBrains Mono for code and labels.
// They used to come from a Google Fonts @import in globals.css, which the
// production CSS bundle drops, so every page fell back to system fonts.
// next/font downloads them at build time and serves them from this app.
const geist = Geist({ subsets: ["latin"], variable: "--font-geist", display: "swap" });
const syne = Syne({ subsets: ["latin"], variable: "--font-syne", display: "swap" });
const playfair = Playfair_Display({ subsets: ["latin"], style: ["normal", "italic"], variable: "--font-playfair", display: "swap" });
const jetbrainsMono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-jetbrains-mono", display: "swap" });

export const fontVariables = [geist, syne, playfair, jetbrainsMono].map((f) => f.variable).join(" ");
