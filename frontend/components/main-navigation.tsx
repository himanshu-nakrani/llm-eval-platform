"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

const navigation = [
  { href: "/", label: "Overview" },
  { href: "/traces", label: "Traces" },
  { href: "/datasets", label: "Datasets" },
  { href: "/evaluations", label: "Evaluations" },
  { href: "/retention", label: "Retention" },
  { href: "/reviews", label: "Reviews" },
  { href: "/calibrations", label: "Calibrations" },
] as const;

const NAV_EDGE_PADDING_PX = 8;

export function revealActiveNavigation(nav: HTMLElement | null): void {
  const active = nav?.querySelector<HTMLElement>('[aria-current="page"]');
  if (!nav || !active) {
    return;
  }

  const navRect = nav.getBoundingClientRect();
  const activeRect = active.getBoundingClientRect();
  if (activeRect.left >= navRect.left && activeRect.right <= navRect.right) {
    return;
  }

  const delta = activeRect.left < navRect.left
    ? activeRect.left - navRect.left - NAV_EDGE_PADDING_PX
    : activeRect.right - navRect.right + NAV_EDGE_PADDING_PX;
  const maximum = Math.max(0, nav.scrollWidth - nav.clientWidth);
  nav.scrollLeft = Math.min(maximum, Math.max(0, nav.scrollLeft + delta));
}

export function MainNavigation() {
  const pathname = usePathname();
  const navRef = useRef<HTMLElement>(null);

  useEffect(() => {
    revealActiveNavigation(navRef.current);
  }, [pathname]);

  return (
    <nav ref={navRef} className="main-nav" aria-label="Primary navigation">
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
