import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MainNavigation, revealActiveNavigation } from "@/components/main-navigation";

const router = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({
  usePathname: () => router.pathname,
}));

describe("MainNavigation", () => {
  beforeEach(() => {
    router.pathname = "/";
  });

  it("marks only the overview active at the root", () => {
    const html = renderToStaticMarkup(<MainNavigation />);

    expect(html.match(/aria-current="page"/g)).toHaveLength(1);
    expect(html).toMatch(/<a(?=[^>]*aria-current="page")(?=[^>]*href="\/")[^>]*>Overview<\/a>/);
    expect(html).not.toMatch(/<a(?=[^>]*aria-current="page")(?=[^>]*href="\/traces")[^>]*>/);
  });

  it("marks the parent section active on detail routes", () => {
    router.pathname = "/evaluations/run-1";
    const html = renderToStaticMarkup(<MainNavigation />);

    expect(html.match(/aria-current="page"/g)).toHaveLength(1);
    expect(html).toMatch(/<a(?=[^>]*aria-current="page")(?=[^>]*href="\/evaluations")[^>]*>Evaluations<\/a>/);
    expect(html).not.toMatch(/<a(?=[^>]*aria-current="page")(?=[^>]*href="\/")[^>]*>/);
  });

  it("reveals an active link beyond the right edge without scrolling the page", () => {
    const nav = navigationFixture({ scrollLeft: 0 }, { left: 557, right: 663 });

    revealActiveNavigation(nav);

    expect(nav.scrollLeft).toBe(297);
  });

  it("reveals an active link beyond the left edge", () => {
    const nav = navigationFixture({ scrollLeft: 500 }, { left: -100, right: -20 });

    revealActiveNavigation(nav);

    expect(nav.scrollLeft).toBe(376);
  });

  it("leaves an already visible active link unchanged", () => {
    const nav = navigationFixture({ scrollLeft: 120 }, { left: 100, right: 180 });

    revealActiveNavigation(nav);

    expect(nav.scrollLeft).toBe(120);
  });

  it("clamps reveal positions to the navigation scroll bounds", () => {
    const first = navigationFixture({ scrollLeft: 0 }, { left: -20, right: 40 });
    const last = navigationFixture({ scrollLeft: 0, scrollWidth: 500 }, { left: 600, right: 700 });

    revealActiveNavigation(first);
    revealActiveNavigation(last);

    expect(first.scrollLeft).toBe(0);
    expect(last.scrollLeft).toBe(142);
  });
});

function navigationFixture(
  overrides: { scrollLeft: number; scrollWidth?: number },
  activeRect: { left: number; right: number },
): HTMLElement {
  const nav = {
    clientWidth: 358,
    scrollLeft: overrides.scrollLeft,
    scrollWidth: overrides.scrollWidth ?? 800,
    getBoundingClientRect: () => ({ left: 16, right: 374 }),
    querySelector: () => ({ getBoundingClientRect: () => activeRect }),
  };
  return nav as unknown as HTMLElement;
}
