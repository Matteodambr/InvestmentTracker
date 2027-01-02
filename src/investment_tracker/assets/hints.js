// Keep an explanation inside the window when its question mark is near the right edge.
(() => {
  const place = (event) => {
    const tip = event.target.matches?.(".hint") && event.target.nextElementSibling;
    if (!tip) return;
    tip.style.transform = "";
    const excess = tip.getBoundingClientRect().right - (document.documentElement.clientWidth - 8);
    if (excess > 0) tip.style.transform = `translateX(${-excess}px)`;
  };
  document.addEventListener("mouseover", place);
  document.addEventListener("focusin", place);
})();
