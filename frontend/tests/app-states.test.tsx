import { Children, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  redirect: vi.fn(),
}));

vi.mock("next/navigation", () => ({ redirect: mocks.redirect }));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));
vi.mock("@/components/login-form", () => ({ LoginForm: () => <div>Login form</div> }));

import ErrorBoundary from "@/app/error";
import Loading from "@/app/loading";
import LoginPage from "@/app/login/page";
import NotFound from "@/app/not-found";
import RetentionLoading from "@/app/retention/loading";

describe("workbench route states", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("withholds render error details and invokes the supplied reset action", () => {
    // Arrange
    const reset = vi.fn();
    const tree = ErrorBoundary({
      error: Object.assign(new Error("raw-render-marker"), { digest: "digest-123" }),
      reset,
    }) as ReactElement<{ children: ReactNode }>;

    // Act
    const html = renderToStaticMarkup(tree);
    const button = Children.toArray(tree.props.children).find(
      (child) => isValidElement(child) && child.type === "button",
    ) as ReactElement<{ onClick: () => void }>;
    button.props.onClick();

    // Assert
    expect(html).not.toContain("raw-render-marker");
    expect(html).toContain("digest-123");
    expect(html).toContain("Try again");
    expect(reset).toHaveBeenCalledTimes(1);
  });

  it.each([
    [Loading, "Loading live workbench data"],
    [RetentionLoading, "Loading content-free retention tombstones"],
  ])("announces the loading state politely", (Component, message) => {
    // Arrange / act
    const html = renderToStaticMarkup(<Component />);

    // Assert
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-live="polite"');
    expect(html).toContain(message);
  });

  it("offers a route back to the overview for unknown pages", () => {
    // Arrange / act
    const html = renderToStaticMarkup(<NotFound />);

    // Assert
    expect(html).toContain("Page not found");
    expect(html).toContain('href="/"');
    expect(html).toContain("Return to overview");
  });

  it("redirects an authenticated reviewer away from login", async () => {
    // Arrange
    mocks.getSession.mockResolvedValue({ identity: { reviewer_id: "reviewer-a" } });
    mocks.redirect.mockImplementation(() => {
      throw new Error("NEXT_REDIRECT");
    });

    // Act / assert
    await expect(LoginPage()).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith("/");
  });

  it("renders the login form when no valid session exists", async () => {
    // Arrange
    mocks.getSession.mockResolvedValue(null);

    // Act
    const html = renderToStaticMarkup(await LoginPage());

    // Assert
    expect(html).toContain("Sign in to the workbench");
    expect(html).toContain("Login form");
    expect(mocks.redirect).not.toHaveBeenCalled();
  });
});
