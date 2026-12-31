/* Pop-ups: a link to one of these sites opens in a window over Homepage
   instead of a new page. Escape, the x, or a click outside closes it. */
(function () {
  const POPUPS = [
    { url: "https://mcaccess.example.net", title: "Minecraft Access", w: "430px", h: "500px" },
    { url: "https://docs.example.net", title: "Lab docs", w: "1200px", h: "900px" }
  ];
  const ID = "homepage-popup";
  function closeModal() {
    const old = document.getElementById(ID);
    if (old) old.remove();
    document.removeEventListener("keydown", onKey);
  }
  function onKey(e) {
    if (e.key === "Escape") closeModal();
  }
  function openModal(p, href) {
    closeModal();
    const shade = document.createElement("div");
    shade.id = ID;
    shade.style.cssText = "position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(5,10,20,.6);backdrop-filter:blur(3px)";
    const panel = document.createElement("div");
    panel.style.cssText = "position:relative;width:min(" + p.w + ",100%);height:min(" + p.h + ",calc(100vh - 32px));padding:44px 14px 12px;border-radius:12px;background:#1e293b!important;box-shadow:0 20px 60px rgba(0,0,0,.5)";
    const title = document.createElement("div");
    title.textContent = p.title;
    title.style.cssText = "position:absolute;top:13px;left:16px;color:#fff;font:600 15px system-ui,sans-serif";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "\u00D7";
    close.setAttribute("aria-label", "Close");
    close.style.cssText = "position:absolute;top:6px;right:10px;width:32px;height:32px;border:0;background:transparent;color:#cbd5e1;font-size:22px;cursor:pointer";
    close.onclick = closeModal;
    const frame = document.createElement("iframe");
    frame.src = href;
    frame.title = p.title;
    frame.style.cssText = "display:block;width:100%;height:100%;border:0;background:#1e293b!important;color-scheme:dark";
    panel.append(title, close, frame);
    shade.append(panel);
    shade.addEventListener("click", (e) => { if (e.target === shade) closeModal(); });
    document.addEventListener("keydown", onKey);
    document.body.append(shade);
  }
  document.addEventListener("click", (e) => {
    const link = e.target.closest ? e.target.closest("a[href]") : null;
    if (!link) return;
    const p = POPUPS.find((x) => link.href.startsWith(x.url));
    if (!p) return;
    e.preventDefault();
    e.stopPropagation();
    openModal(p, link.href);
  }, true);
})();
