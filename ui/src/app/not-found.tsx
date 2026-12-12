import Link from "next/link";
import { SearchX } from "lucide-react";

// Shown for unknown URLs and for projects or deployments the API says don't
// exist (or that the signed-in user can't see).
export default function NotFound() {
  return (
    <div className="flex h-[80vh] flex-col items-center justify-center space-y-4 text-center">
      <div className="rounded-full bg-brand/10 p-4">
        <SearchX className="h-10 w-10 text-brand" />
      </div>
      <h2 className="text-xl font-semibold text-text-primary">Page not found</h2>
      <p className="text-text-secondary max-w-md text-sm">
        This page doesn&apos;t exist, or it belongs to a project you aren&apos;t a member of.
      </p>
      <Link href="/" className="btn-primary mt-4 text-sm px-4 py-2">
        Back to projects
      </Link>
    </div>
  );
}
