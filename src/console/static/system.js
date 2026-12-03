document.addEventListener("click", (event) => {
  if (event.target.closest("[data-system-refresh]")) {
    htmx.trigger(document.body, "refresh");
  }
});
