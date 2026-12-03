// 부분 갱신이 실패하면(5xx, 게이트웨이 502, 네트워크 오류) 이전 내용을 두지 않고 회색 실패 상태를 보인다.
// 문구는 템플릿이 번역해 data-failed-text에 넣어 둔다.
function showFailed(event) {
  const section = event.detail.target || event.target;
  const text = section && section.dataset && section.dataset.failedText;
  if (!text) return;
  const sym = document.createElement("span");
  sym.className = "sym";
  sym.setAttribute("aria-hidden", "true");
  sym.textContent = "◌";
  const level = document.createElement("span");
  level.className = "lv lv-gray";
  level.append(sym, " " + text);
  const line = document.createElement("p");
  line.append(level);
  const box = document.createElement("div");
  box.className = "sys-failed";
  box.append(line);
  section.querySelectorAll(":scope > :not(h2)").forEach((node) => node.remove());
  section.append(box);
}

document.addEventListener("htmx:responseError", showFailed);
document.addEventListener("htmx:sendError", showFailed);

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-system-refresh]")) {
    htmx.trigger(document.body, "refresh");
  }
});
