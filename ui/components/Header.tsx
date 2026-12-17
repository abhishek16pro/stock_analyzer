"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useStatus } from "./StatusProvider";
import { hms, int } from "@/lib/format";

const NAV = [
  { href: "/", label: "Dashboard" },
  { href: "/instruments", label: "Select stocks" },
  { href: "/orb-lab", label: "ORB Lab" },
  { href: "/swing-lab", label: "Swing Lab" },
  { href: "/options-lab", label: "Options Lab" },
  { href: "/verify", label: "Verify" },
  { href: "/logs", label: "Logs" },
  { href: "/settings", label: "Settings" },
];

function Badge({ tone, children, title }: { tone: "ok" | "warn" | "fail" | ""; children: React.ReactNode; title?: string }) {
  return (
    <span className={`badge ${tone}`} title={title}>
      {children}
    </span>
  );
}

export function Header() {
  const pathname = usePathname();
  const { status, error } = useStatus();
  const s = status;

  return (
    <header className="topbar">
      <div className="brand">Market Data</div>
      <nav>
        {NAV.map((n) => (
          <Link key={n.href} href={n.href} className={pathname === n.href ? "active" : ""}>
            {n.label}
          </Link>
        ))}
      </nav>
      <div className="badges">
        {error && !s ? (
          <Badge tone="fail" title={error}>Service offline: run `python -m marketdata serve`</Badge>
        ) : s ? (
          <>
            <Badge tone={s.login.logged_in ? "ok" : "warn"} title={s.login.created_at ? `token from ${s.login.created_at}` : ""}>
              {s.login.logged_in ? `Fyers · ${s.login.name || s.login.fy_id || "logged in"}` : "Fyers · not logged in"}
            </Badge>
            <Badge tone={s.services.postgres.ok ? "ok" : "fail"} title={s.services.postgres.error}>Postgres</Badge>
            <Badge tone={s.services.redis.ok ? "ok" : "fail"} title={s.services.redis.error}>Redis</Badge>
            <Badge tone={s.stream?.connected ? "ok" : s.stream?.running ? "warn" : ""} title={s.stream?.error || ""}>
              {s.stream?.connected ? `Live · ${int(s.stream.ticks)} ticks` : s.stream?.running ? "Connecting…" : "Stream off"}
            </Badge>
            <Badge tone={s.market.open ? "ok" : ""}>{s.market.open ? "Market open" : "Market closed"}</Badge>
            <span className="clock">IST {hms(s.now)}</span>
          </>
        ) : (
          <Badge tone="">Connecting…</Badge>
        )}
      </div>
    </header>
  );
}
