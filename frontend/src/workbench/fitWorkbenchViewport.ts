export function fitWorkbenchViewport(root: HTMLElement) {
  const baseWidth = Number.parseFloat(
    getComputedStyle(root).getPropertyValue("--workbench-canvas-width"),
  );
  if (!(baseWidth > 0)) return;

  let opening: { width: number; height: number; density: number; availableWidth: number } | undefined;
  let frame = 0;

  const fit = () => {
    frame = 0;
    if (!root.querySelector(":scope > .v19-fidelity-shell")) return;

    const { innerWidth: width, innerHeight: height, devicePixelRatio: density } = window;
    const availableWidth = document.body.clientWidth;
    if (availableWidth <= 1 || height <= 1) return;
    opening ??= { width, height, density, availableWidth };

    // Continue fitting loaded content to the opening viewport. Later window
    // resizing or browser zoom pans and scales this same layout.
    if (width !== opening.width || height !== opening.height || density !== opening.density) return;

    root.style.removeProperty("--workbench-layout-width");
    const tables = root.querySelectorAll<HTMLElement>(
      'main :is(.table-scroll, [data-slot="table-container"][data-table-scroll="self"])',
    );
    const extraWidth = Math.max(0, ...Array.from(tables, (table) => table.scrollWidth - table.clientWidth));
    if (extraWidth > 0) {
      // Wide business tables extend the canvas so their final column fits too.
      root.style.setProperty("--workbench-layout-width", `${baseWidth + extraWidth + 1}px`);
    }

    // Scroll dimensions are in layout units, before CSS zoom. Leave one
    // viewport pixel for rounding of fractional borders and glyphs.
    const scale = Math.min(
      (opening.availableWidth - 1) / Math.max(1, root.scrollWidth),
      (opening.height - 1) / Math.max(1, root.scrollHeight),
    );
    document.documentElement.style.setProperty("--workbench-frame-scale", String(scale));
  };
  const scheduleFit = () => {
    if (!frame) frame = requestAnimationFrame(fit);
  };
  new ResizeObserver(scheduleFit).observe(root);
  new MutationObserver(scheduleFit).observe(root, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ["hidden"],
  });
  window.addEventListener("resize", scheduleFit);
}
