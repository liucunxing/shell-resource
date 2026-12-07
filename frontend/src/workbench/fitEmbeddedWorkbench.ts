export function fitEmbeddedWorkbench(root: HTMLElement) {
  if (window.self === window.top || window.matchMedia("(pointer: coarse)").matches) return;

  const viewport = document.documentElement;
  const canvasWidth = Number.parseFloat(
    getComputedStyle(viewport).getPropertyValue("--workbench-canvas-width"),
  );
  if (!(canvasWidth > 0)) return;

  const openingDensity = window.devicePixelRatio;
  viewport.dataset.workbenchEmbed = "";
  const fit = () => {
    // Browser zoom also resizes the iframe. Keep its original fit in that case
    // so native zoom scales the canvas instead of triggering a fresh fit.
    if (window.devicePixelRatio !== openingDensity) return;
    const width = document.body.clientWidth;
    const height = window.innerHeight;
    if (width <= 1 || height <= 1) return;

    // offsetHeight measures the layout before CSS zoom. Leave one pixel for
    // fractional border and font rounding at the fitted edges.
    const scale = Math.min(1, (width - 1) / canvasWidth, (height - 1) / Math.max(1, root.offsetHeight));
    viewport.style.setProperty("--workbench-frame-scale", String(scale));
  };
  new ResizeObserver(fit).observe(root);
  fit();
  window.addEventListener("resize", fit);
}
