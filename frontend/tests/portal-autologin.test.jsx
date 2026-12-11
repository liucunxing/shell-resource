import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

const { effects, getDevelopmentEmail, manualLogin, setDevelopmentEmail, workspace } = vi.hoisted(() => ({
  effects: [],
  getDevelopmentEmail: vi.fn(),
  manualLogin: vi.fn(),
  setDevelopmentEmail: vi.fn(),
  workspace: vi.fn(),
}));

vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal()),
  useEffect: (effect) => effects.push(effect),
}));
vi.mock("../src/workbench/api.js", () => ({
  acceptPortalEmail: vi.fn(),
  getDevelopmentEmail,
  manualLogin,
  setDevelopmentEmail,
  setPlanningVersion: vi.fn(),
  workspace,
}));

import { WorkbenchProvider, useWorkbench } from "../src/workbench/WorkbenchContext.jsx";

beforeEach(() => {
  effects.length = 0;
  vi.clearAllMocks();
  workspace.mockResolvedValue({ identity: { email: "portal@example.com", role: "admin" } });
});
afterEach(() => vi.restoreAllMocks());

describe("Portal startup permission check", () => {
  it("loads the workspace automatically when Portal supplied an email", async () => {
    getDevelopmentEmail.mockReturnValue("portal@example.com");
    renderToStaticMarkup(<WorkbenchProvider><span /></WorkbenchProvider>);
    effects[0]();
    await vi.waitFor(() => expect(workspace).toHaveBeenCalledOnce());
  });

  it("leaves the login screen without loading a workspace on direct access", () => {
    getDevelopmentEmail.mockReturnValue("");
    renderToStaticMarkup(<WorkbenchProvider><span /></WorkbenchProvider>);
    effects[0]();
    expect(workspace).not.toHaveBeenCalled();
  });

  it("exchanges form credentials for a session before opening the workbench", async () => {
    let submit;
    function LoginProbe() {
      submit = useWorkbench().setDevelopmentEmail;
      return null;
    }
    getDevelopmentEmail.mockReturnValue("owner@example.test");
    manualLogin.mockResolvedValue({ sessionToken: "signed-test-token" });
    renderToStaticMarkup(<WorkbenchProvider><LoginProbe /></WorkbenchProvider>);
    await submit("owner@example.test", "test-password");

    expect(manualLogin).toHaveBeenCalledWith("owner@example.test", "test-password");
    expect(setDevelopmentEmail).toHaveBeenCalledWith("owner@example.test", "signed-test-token");
    expect(workspace).toHaveBeenCalledOnce();
  });
});
