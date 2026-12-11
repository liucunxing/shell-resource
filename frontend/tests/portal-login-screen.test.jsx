import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { PortalLogin } from "../src/workbench/WorkbenchApp.jsx";

describe("Portal-only login screen", () => {
  it("shows the current Resource Studio branding", () => {
    const html = renderToStaticMarkup(<PortalLogin email="" loading={false} onSubmit={() => {}} error="" editable={false} />);
    expect(html).toContain("<strong>资源投资工作台</strong>");
    expect(html).toContain("<small>RESOURCE STUDIO</small>");
    expect(html).toContain("让资源 分得细 看得全");
    expect(html).toContain('<p class="login-footer">Resource Studio 资源投资工作台</p>');
    expect(html).not.toContain("壳牌");
    expect(html).not.toContain("内部系统");
  });

  it("does not render an editable email field or a manual login action", () => {
    const html = renderToStaticMarkup(<PortalLogin email="portal@example.com" loading={false} onSubmit={() => {}} error="" editable={false} />);
    expect(html).toContain("portal@example.com");
    expect(html).toContain("邮箱由帆软 Portal 自动传入，不能手工修改。");
    expect(html).toContain("请从已授权的帆软 Portal 链接跳转至本系统");
    expect(html).toMatch(/<input[^>]*readonly/);
    expect(html).toContain("进入工作台");
  });

  it("permits manual email entry when enabled for testing", () => {
    const html = renderToStaticMarkup(<PortalLogin email="portal@example.com" loading={false} onSubmit={() => {}} error="" editable />);
    expect(html).toContain("portal@example.com");
    expect(html).not.toMatch(/<input[^>]*readonly=""/);
    expect(html).toContain('aria-readonly="false"');
    expect(html).toContain("请输入工作邮箱");
    expect(html).toContain('type="password"');
    expect(html).toMatch(/autocomplete="current-password"/i);
    expect(html).not.toContain('class="login-session-note"');
  });

  it("prevents editing and repeat submission while checking permissions", () => {
    const html = renderToStaticMarkup(<PortalLogin email="portal@example.com" loading onSubmit={() => {}} error="" editable />);
    expect(html).toMatch(/<input[^>]*disabled/);
    expect(html).toMatch(/<button[^>]*disabled/);
  });
});
