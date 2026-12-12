import { auth } from "@/auth"

export default auth((req) => {
  // A session whose GitHub token couldn't be refreshed is treated as signed out.
  const isAuth = !!req.auth && !(req.auth as { error?: string }).error;
  const isPublicPage = req.nextUrl.pathname === "/";
  
  if (!isAuth && !isPublicPage) {
    const newUrl = new URL("/", req.nextUrl.origin)
    return Response.redirect(newUrl)
  }

  if (isAuth && isPublicPage) {
    const newUrl = new URL("/dashboard", req.nextUrl.origin)
    return Response.redirect(newUrl)
  }
})

// Skip API routes, Next's assets and public files. icon.png is the site icon:
// redirecting it would leave signed-out visitors (the landing page) without one.
export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|icon.png|devops_bg.png).*)"],
}
