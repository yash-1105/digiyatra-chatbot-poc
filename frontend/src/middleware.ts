import { NextResponse, type NextRequest } from "next/server";
import { createHmac } from "node:crypto";
import { isIP } from "node:net";
import { ADMIN_SESSION_COOKIE, validateAdminSession } from "@/lib/admin-session";

/**
 * Redirect on the same host the browser used (host-only cookies). The host comes from the Host header that the
 * edge (Vercel, or nginx with `proxy_set_header Host $host;`) passes on, never from X-Forwarded-Host, and must be
 * one of SITE_HOSTS when that allow-list is configured. `no-store` keeps a shared cache from storing a redirect
 * built from a forged header. Next.js normalises 127.0.0.1 to "localhost", so a plain Response is used.
 */
function redirectTo(request: NextRequest, path: string): NextResponse {
  const allowed = (process.env.SITE_HOSTS ?? "").split(",").map((h) => h.trim().toLowerCase()).filter(Boolean);
  const host = (request.headers.get("host") ?? "").toLowerCase();
  const plain = /^[a-z0-9.-]+(:\d+)?$/.test(host);
  const safeHost = allowed.length ? (allowed.includes(host) ? host : (allowed[0] ?? host)) : plain ? host : request.nextUrl.host;
  const proto = (request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol).replace(/:$/, "").split(",")[0]?.trim();
  const location = `${proto === "https" ? "https" : "http"}://${safeHost}${path}`;
  return new NextResponse(null, { status: 307, headers: { Location: location, "Cache-Control": "no-store" } });
}

/**
 * The visitor's address as written by our own edge proxy, never by the visitor: Vercel's
 * x-vercel-forwarded-for, or, when self-hosted, the header named by CLIENT_IP_HEADER that the reverse
 * proxy overwrites with the connection's address (nginx: `proxy_set_header X-Real-IP $remote_addr;`).
 */
function edgeClientIp(request: NextRequest): string {
  if (process.env.VERCEL === "1") return request.headers.get("x-vercel-forwarded-for") ?? "";
  const header = process.env.CLIENT_IP_HEADER?.trim().toLowerCase();
  return header ? (request.headers.get(header) ?? "") : "";
}

/**
 * Protects every /admin route except the login page by validating the session with
 * the backend. Signed-in admins visiting /admin/login are sent to the dashboard.
 */
export async function middleware(request: NextRequest) {
  const forwardRequest = () => {
    const headers = new Headers(request.headers);
    headers.delete("x-dy-client-ip");
    headers.delete("x-dy-client-signature");
    const ip = edgeClientIp(request);
    const secret = process.env.PROXY_SHARED_SECRET;
    if (secret && isIP(ip)) {
      headers.set("x-dy-client-ip", ip);
      headers.set("x-dy-client-signature", createHmac("sha256", secret).update(ip).digest("hex"));
    }
    return NextResponse.next({ request: { headers } });
  };
  const { pathname, search } = request.nextUrl;
  if (pathname !== "/admin" && !pathname.startsWith("/admin/")) return forwardRequest();
  const token = request.cookies.get(ADMIN_SESSION_COOKIE)?.value;
  const isLogin = pathname === "/admin/login" || pathname.startsWith("/admin/login/");

  if (isLogin) {
    if (token && (await validateAdminSession(token))) {
      return redirectTo(request, "/admin/dashboard");
    }
    return forwardRequest();
  }

  if (!(await validateAdminSession(token))) {
    return redirectTo(request, `/admin/login?next=${encodeURIComponent(`${pathname}${search}`)}`);
  }
  return forwardRequest();
}

export const config = {
  matcher: ["/:path*"],
  runtime: "nodejs",
};
