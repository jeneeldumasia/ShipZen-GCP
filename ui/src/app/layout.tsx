import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";

// Geist, served from the app itself (no request to Google Fonts).
const geistSans = localFont({ src: "./fonts/GeistVF.woff", variable: "--font-geist-sans", weight: "100 900", display: "swap" });
const geistMono = localFont({ src: "./fonts/GeistMonoVF.woff", variable: "--font-geist-mono", weight: "100 900", display: "swap" });
const fontVars = `${geistSans.variable} ${geistMono.variable}`;
export const metadata: Metadata = {
  title: { default: "ShipZen", template: "%s · ShipZen" },
  description: "Internal Developer Platform",
};

import { auth } from "@/auth";
import { getBaseUrl } from "@/lib/api";

import { ThemeProvider } from "@/components/ThemeProvider";
import { CommandPalette } from "@/components/CommandPalette";
import { Navigation } from "@/components/Navigation";
import { PlatformBanner } from "@/components/PlatformBanner";
import type { PlatformStatus } from "@/lib/api";
import { Toaster } from "sonner";

import { ViewTransitions } from 'next-view-transitions';

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const session = await auth();
  
  // Admin announcement and deploy freeze, shown above every page.
  let platformStatus: PlatformStatus | null = null;
  const token = (session as { accessToken?: string } | null)?.accessToken;
  if (token) {
    try {
      const res = await fetch(`${getBaseUrl()}/platform/status`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store'
      });
      if (res.ok) platformStatus = await res.json();
    } catch (e) {
      console.error("Failed to fetch platform status", e);
    }
  }

  if (!session) {
    return (
      <ViewTransitions>
        <html lang="en" suppressHydrationWarning className={fontVars}>
          <body className="bg-mesh min-h-screen antialiased">
            <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
              {children}
              <Toaster position="bottom-right" theme="system" />
            </ThemeProvider>
          </body>
        </html>
      </ViewTransitions>
    );
  }

  return (
    <ViewTransitions>
      <html lang="en" suppressHydrationWarning className={fontVars}>
        <body className="bg-mesh min-h-screen antialiased">
          <ThemeProvider
            attribute="class"
            defaultTheme="system"
            enableSystem
            disableTransitionOnChange
          >
            <Navigation />
            {/* App shell: sidebar on large screens (Navigation), top bar below that. */}
            <div className="min-h-screen lg:pl-64">
              <div className="mx-auto w-full max-w-6xl px-5 sm:px-8 lg:px-10 pt-20 lg:pt-10 pb-16">
                <PlatformBanner status={platformStatus} />
                <main className="w-full animate-fade-in relative">
                  {children}
                </main>
              </div>
            </div>
            <CommandPalette />
            <Toaster position="bottom-right" theme="system" />
          </ThemeProvider>
        </body>
      </html>
    </ViewTransitions>
  );
}
