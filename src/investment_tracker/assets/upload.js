// Accept a CSV dropped anywhere on the page. Without this, a drop that misses the box makes
// the browser leave the dashboard and open the file instead.
(() => {
  const hasFile = (event) => event.dataTransfer && [...event.dataTransfer.types].includes("Files");
  const highlight = (on) => document.body.classList.toggle("dropping", on);

  window.addEventListener("dragover", (event) => {
    if (!hasFile(event)) return;
    event.preventDefault();
    highlight(true);
  });
  window.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget) highlight(false);
  });
  window.addEventListener("drop", (event) => {
    highlight(false);
    if (!hasFile(event)) return;
    event.preventDefault();
    const input = document.querySelector("#upload input[type=file]");
    // The box itself already handles a drop inside it.
    if (event.target.closest("#upload") || !input || !document.getElementById("busy").hidden) return;
    input.files = event.dataTransfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
})();
