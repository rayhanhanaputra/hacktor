import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Optimistic redirect to /login when there is no session cookie.
 * Real access control is the backend: every /api route rejects requests without a
 * valid session, so a forged cookie only gets an empty page shell.
 */
export function proxy(request: NextRequest) {
  if (!request.cookies.has("hacktor_session")) {
    const url = new URL("/login", request.url);
    const next = request.nextUrl.pathname + request.nextUrl.search;
    if (next !== "/") url.searchParams.set("next", next);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // everything except the login page, the API (backend enforces auth), Next internals and static assets
  matcher: ["/((?!login|api|_next/static|_next/image|icon.svg|favicon.ico|robots.txt).*)"],
};
