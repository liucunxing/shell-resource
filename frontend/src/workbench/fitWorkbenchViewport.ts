const SCREEN_CHECK_INTERVAL_MS = 500;
const SCREEN_RESIZE_SETTLE_MS = 1000;

function getScreenGeometry() {
  const { width, height, availWidth, availHeight } = window.screen;
  return `${width}x${height}/${availWidth}x${availHeight}`;
}

export function fitWorkbenchViewport(root: HTMLElement) {
  const baseWidth = Number.parseFloat(
    getComputedStyle(root).getPropertyValue("--workbench-canvas-width"),
  );
  if (!(baseWidth > 0)) return;

  let opening: {
    width: number;
    height: number;
    density: number;
    screenGeometry: string;
  } | undefined;
  let frame = 0;
  let refitUntil = 0;

  const positionDialogs = () => {
    const rect = root.getBoundingClientRect();
    const left = Math.max(0, rect.left);
    const right = Math.min(document.documentElement.clientWidth, rect.right);
    document.documentElement.style.setProperty("--workbench-dialog-center", `${(left + Math.max(left, right)) / 2}px`);
  };

  const fit = () => {
    frame = 0;
    if (!root.querySelector(":scope > .v19-fidelity-shell")) return;

    const documentElement = document.documentElement;
    const visual = window.visualViewport;
    // Touch emulation can temporarily zoom out to fit the old oversized
    // canvas. Undo that factor to recover the device's viewport dimensions.
    const width = visual && visual.scale < 1 ? Math.round(visual.width * visual.scale) : window.innerWidth;
    const height = visual && visual.scale < 1 ? Math.round(visual.height * visual.scale) : window.innerHeight;
    const availableWidth = Math.min(width, document.body.clientWidth);
    if (availableWidth <= 1 || height <= 1) return;
    const density = window.devicePixelRatio;
    const screenGeometry = getScreenGeometry();
    const now = performance.now();
    if (opening && opening.screenGeometry !== screenGeometry) {
      // The screen and OnePage iframe can report their new dimensions in
      // separate frames. Keep updating the fit while the iframe settles.
      refitUntil = now + SCREEN_RESIZE_SETTLE_MS;
    }
    if (!opening || now < refitUntil) {
      opening = { width, height, density, screenGeometry };
    } else if (width !== opening.width || height !== opening.height || density !== opening.density) {
      // Ordinary window resizing or browser zoom keeps the current fit.
      return;
    }

    // All pages share one canvas size. Wide tables scroll inside their own regions.
    const scale = (availableWidth - 1) / baseWidth;
    documentElement.style.setProperty("--workbench-frame-scale", String(scale));
    positionDialogs();
  };
  const scheduleFit = () => {
    if (!frame) frame = requestAnimationFrame(fit);
  };
  const checkScreenGeometry = () => {
    if (!document.hidden && opening && opening.screenGeometry !== getScreenGeometry()) {
      scheduleFit();
    }
  };
  new ResizeObserver(scheduleFit).observe(root);
  new MutationObserver(scheduleFit).observe(root, { childList: true });
  window.addEventListener("resize", scheduleFit);
  window.addEventListener("resize", positionDialogs);
  window.addEventListener("scroll", positionDialogs, { passive: true });
  window.visualViewport?.addEventListener("resize", scheduleFit);
  const screen = window.screen as Screen & Partial<EventTarget>;
  screen.addEventListener?.("change", scheduleFit);
  // Some embedded browsers update the screen values without a change event.
  document.addEventListener("visibilitychange", checkScreenGeometry);
  window.setInterval(checkScreenGeometry, SCREEN_CHECK_INTERVAL_MS);
}
