"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const navigation = [
  { href: "/", label: "Overview" },
  { href: "/traces", label: "Traces" },
  { href: "/datasets", label: "Datasets" },
  { href: "/evaluations", label: "Evaluations" },
  { href: "/retention", label: "Retention" },
  { href: "/reviews", label: "Reviews" },
  { href: "/calibrations", label: "Calibrations" },
] as const;

export function MainNavigation() {
  const pathname = usePathname();
  return (
    <nav className="main-nav" aria-label="Primary navigation">
      {navigation.map((item) => {
        const active = item.href === "/"
          ? pathname === "/"
          : pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
