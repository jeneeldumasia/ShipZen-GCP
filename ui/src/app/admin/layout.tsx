import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { getBaseUrl } from "@/lib/api";
import { AdminSidebar } from "./AdminSidebar";

export default async function AdminLayout({ children }: { children: React.ReactNode }) {
  const session = await auth();
  if (!session) {
    redirect("/");
  }

  const token = (session as { accessToken?: string }).accessToken;
  
  // Verify admin status
  try {
    const res = await fetch(`${getBaseUrl()}/users/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store'
    });
    if (res.ok) {
      const data = await res.json();
      if (!data.is_admin) {
        redirect("/");
      }
    } else {
      redirect("/");
    }
  } catch {
    redirect("/");
  }

  return (
    <div>
      {/* Admin pages as tabs on small screens; the main sidebar lists them on large ones. */}
      <AdminSidebar />
      <div className="min-w-0">{children}</div>
    </div>
  );
}
