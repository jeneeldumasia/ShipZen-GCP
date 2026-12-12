import { LoginButton } from "@/components/LoginButton";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Link } from 'next-view-transitions';
import { Activity, Eye, GitBranch, RotateCcw } from "lucide-react";
import { Logo } from "@/components/Logo";

export const dynamic = "force-dynamic";

// Auth.js error codes (?error=...) mapped to something a person can act on.
const SIGN_IN_ERRORS: Record<string, string> = {
  AccessDenied:
    "This GitHub account isn't allowed in. ShipZen is invite-only: sign in with an invited account, or ask an admin for an invitation.",
  Configuration: "Sign-in is misconfigured on the server. Try again later.",
  Verification: "That sign-in link has expired. Sign in again.",
};

export default async function LandingPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[] }>;
}) {
  const raw = (await searchParams).error;
  const errorCode = Array.isArray(raw) ? raw[0] : raw;
  const signInError = errorCode
    ? SIGN_IN_ERRORS[errorCode] ?? "Sign-in didn't work. Try again."
    : null;
  const hasGithub = !!(process.env.OAUTH_CLIENT_ID || process.env.SHIPZEN_OAUTH_CLIENT_ID);

  const isStubAuthEnabled = process.env.ENABLE_LOCAL_STUB_AUTH === "true";

  return (
    <div className="relative flex min-h-screen flex-col overflow-hidden bg-canvas-bg selection:bg-brand/20 selection:text-text-primary">
      {/* Grid and glow behind everything */}
      <div aria-hidden className="pointer-events-none absolute inset-0 bg-[linear-gradient(to_right,rgb(var(--canvas-border)/0.45)_1px,transparent_1px),linear-gradient(to_bottom,rgb(var(--canvas-border)/0.45)_1px,transparent_1px)] bg-[size:56px_56px] [mask-image:radial-gradient(ellipse_at_center,black_20%,transparent_75%)]" />
      <div aria-hidden className="pointer-events-none absolute -top-40 left-1/2 h-[520px] w-[820px] -translate-x-1/2 rounded-full bg-brand/20 blur-[140px]" />

      <header className="relative z-10 mx-auto flex w-full max-w-6xl items-center justify-between px-6 py-6">
        <Link href="/" className="flex items-center gap-2.5">
          <Logo size={28} />
          <span className="text-base font-semibold tracking-tight text-text-primary">ShipZen</span>
        </Link>
        <ThemeToggle />
      </header>

      <main className="relative z-10 mx-auto grid w-full max-w-6xl flex-1 grid-cols-1 items-center gap-12 px-6 pb-16 pt-8 lg:grid-cols-[1.15fr_1fr] lg:gap-16">
        <div className="animate-fade-in">
          <span className="inline-flex items-center gap-2 rounded-full border border-brand/30 bg-brand/10 px-3 py-1 text-xs font-medium text-brand">
            <span className="h-1.5 w-1.5 rounded-full bg-brand" /> Deploys on Google Cloud
          </span>
          <h1 className="mt-6 text-4xl font-semibold leading-[1.08] tracking-tight text-text-primary md:text-5xl xl:text-[3.5rem]">
            Push to GitHub.<br />
            <span className="bg-gradient-to-r from-brand to-amber-400 bg-clip-text text-transparent">ShipZen does the rest.</span>
          </h1>
          <p className="mt-5 max-w-lg text-lg leading-relaxed text-text-secondary">
            Connect a repository and every push builds, deploys and gets its own address, with logs, metrics and one-click rollback.
          </p>
          <ul className="mt-8 grid max-w-lg grid-cols-1 gap-3 sm:grid-cols-2">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-canvas-border bg-canvas-card text-brand">
                  <Icon size={16} />
                </span>
                <span>
                  <span className="block text-sm font-medium text-text-primary">{title}</span>
                  <span className="block text-sm text-text-secondary">{text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>

        <div className="animate-fade-in" style={{ animationDelay: "120ms", animationFillMode: "both" }}>
          <div className="card mx-auto w-full max-w-md p-8 shadow-card">
            <Logo size={40} />
            <h2 className="mt-6 text-2xl font-semibold tracking-tight text-text-primary">Sign in to ShipZen</h2>
            <p className="mt-1.5 text-sm text-text-secondary">
              ShipZen is invite-only. Use the GitHub account you were invited with.
            </p>

            {signInError && (
              <p role="alert" className="mt-6 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-600 dark:text-red-400">
                {signInError}
              </p>
            )}

            <div className="mt-8">
              <LoginButton hasGithub={hasGithub} isStubAuthEnabled={isStubAuthEnabled} />
            </div>

            <p className="mt-6 border-t border-canvas-border pt-5 text-xs text-text-muted">
              Signing in only reads your GitHub profile and email. Repository access is granted per project.
            </p>
          </div>
        </div>
      </main>

      <footer className="relative z-10 py-6 text-center text-xs text-text-muted">
        © {new Date().getFullYear()} ShipZen
      </footer>
    </div>
  );
}

const FEATURES = [
  { icon: GitBranch, title: "Git push to deploy", text: "Builds start on every push." },
  { icon: Eye, title: "Preview deploys", text: "A live URL for each pull request." },
  { icon: RotateCcw, title: "Instant rollback", text: "Go back to any earlier release." },
  { icon: Activity, title: "Logs and metrics", text: "See what your app is doing." },
];
