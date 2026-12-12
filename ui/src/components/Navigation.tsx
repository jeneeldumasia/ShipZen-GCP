import { Link } from 'next-view-transitions';
import { auth, signOut } from "@/auth";
import { getBaseUrl } from "@/lib/api";
import { LogOut, UserRound } from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { NavLinks, SearchButton } from "@/components/NavLinks";
import { EmailToggle } from "@/components/EmailToggle";
import { Logo } from "@/components/Logo";

/** The app shell's navigation: a fixed sidebar on large screens, a top bar below that. */
export async function Navigation() {
  const session = await auth();
  if (!session) return null;

  const token = (session as { accessToken?: string }).accessToken;
  let isAdmin = false;
  let emailsOn = true;
  try {
    const res = await fetch(`${getBaseUrl()}/users/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store'
    });
    if (res.ok) {
      const data = await res.json();
      isAdmin = !!data.is_admin;
      emailsOn = data.email_notifications !== false;
    }
  } catch {}

  const user = session.user;
  const initials = user?.name
    ? user.name.split(" ").map((w: string) => w[0]).join("").toUpperCase().slice(0, 2)
    : user?.email?.[0]?.toUpperCase() ?? null;

  const signOutForm = (
    <form
      action={async () => {
        "use server";
        await signOut({ redirectTo: "/" });
      }}
    >
      <button
        type="submit"
        className="p-2 rounded-lg text-text-secondary hover:text-text-primary hover:bg-canvas-hover transition-colors"
        title={user?.email ? `Sign out (${user.email})` : "Sign out"}
        aria-label="Sign out"
      >
        <LogOut size={15} />
      </button>
    </form>
  );

  const avatar = (
    <div
      className="w-8 h-8 shrink-0 rounded-full bg-gradient-to-br from-brand to-amber-500 flex items-center justify-center text-[11px] font-bold text-white"
      title={user?.email ?? "Signed in"}
    >
      {initials ?? <UserRound size={14} />}
    </div>
  );

  return (
    <>
      {/* Sidebar (lg and up) */}
      <aside className="hidden lg:flex fixed inset-y-0 left-0 z-40 w-64 flex-col border-r border-canvas-border bg-sidebar-bg/80 backdrop-blur-xl">
        <div className="flex h-16 items-center px-5 border-b border-canvas-border">
          <Link href="/dashboard" className="flex items-center gap-2.5" title="ShipZen">
            <Logo />
            <span className="text-[15px] font-semibold tracking-tight text-text-primary">ShipZen</span>
          </Link>
        </div>

        <div className="px-3 pt-4">
          <SearchButton />
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-6" aria-label="Main">
          <NavLinks isAdmin={isAdmin} variant="sidebar" />
        </nav>

        <div className="border-t border-canvas-border p-3 space-y-3">
          <div className="flex items-center justify-between px-1">
            <ThemeToggle />
            <EmailToggle initial={emailsOn} />
          </div>
          <div className="flex items-center gap-3 rounded-lg px-2 py-2">
            {avatar}
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-text-primary">{user?.name ?? "Signed in"}</p>
              {user?.email && <p className="truncate text-xs text-text-muted">{user.email}</p>}
            </div>
            {signOutForm}
          </div>
        </div>
      </aside>

      {/* Top bar (below lg) */}
      <header className="lg:hidden fixed inset-x-0 top-0 z-40 flex h-14 items-center gap-2 border-b border-canvas-border bg-sidebar-bg/85 backdrop-blur-xl px-4">
        <Link href="/dashboard" className="flex items-center gap-2 mr-1" title="ShipZen">
          <Logo />
        </Link>
        <nav className="flex flex-1 items-center gap-1 overflow-x-auto" aria-label="Main">
          <NavLinks isAdmin={isAdmin} variant="topbar" />
        </nav>
        <EmailToggle initial={emailsOn} />
        {avatar}
        {signOutForm}
      </header>
    </>
  );
}
