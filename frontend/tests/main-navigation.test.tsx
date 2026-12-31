import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MainNavigation } from "@/components/main-navigation";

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
});
