// The menu of the right mouse button: on a page, the tools and what can be done with that
// page; on a thumbnail, the page operations. Everything in it is also in the bar or in the
// panels: the menu only puts it where the mouse already is.
const CTX_PAGE = [
  ["Modifica il testo", "i-edit", "M", () => setTool("edit")],
  ["Aggiungi testo", "i-text", "T", () => setTool("text")],
  ["Evidenzia, note e forme", "i-marker", "A", () => setTool("annotate")],
  ["Firma o immagine", "i-sign", "F", () => setTool("insert")],
  ["Sposta e ridimensiona gli elementi", "i-move", "O", () => setTool("select")],
  "-",
  ["Leggi la scrittura a mano", "i-read", "", () => cmd("analyze")],
  ["Stampa questa pagina", "i-print", "", () => cmd("printPageNow")],
  ["Ruota la pagina", "i-rotate", "", () => cmd("rotatePage")],
];
const CTX_THUMB = [
  ["Ruota", "i-rotate", "", () => cmd("rotatePage")],
  ["Duplica", "i-files", "", () => cmd("duplicatePage")],
  ["Aggiungi una pagina vuota dopo", "i-page-plus", "", () => cmd("insertPage")],
  ["Stampa questa pagina", "i-print", "", () => cmd("printPageNow")],
  "-",
  ["Elimina la pagina", "i-trash", "", () => cmd("deletePage"), "danger"],
];

let ctxField = null;                                // the field whose menu is open
function closeCtx() { ctxField = null; const m = $("#ctxMenu"); if (m) m.remove(); }

// text: the menu of a place where one writes, which must not lose the keyboard nor be closed
function openCtx(x, y, title, items, text) {
  closeCtx();
  if (!text) closePop();
  const m = document.createElement("div");
  m.id = "ctxMenu";
  m.className = "ctx-menu";
  m.innerHTML = title ? `<div class="ctx-title">${esc(title)}</div>` : "";
  m.addEventListener("mousedown", e => e.preventDefault());        // the selection stays
  const sel = text ? "" : String(window.getSelection() || "").trim();
  if (sel) items = [["Copia", "i-files", "Ctrl+C", () => navigator.clipboard.writeText(sel).catch(() => document.execCommand("copy"))], "-", ...items];
  items.forEach(it => {
    if (it === "-") { m.insertAdjacentHTML("beforeend", '<div class="menu-sep"></div>'); return; }
    const [label, icon, key, run, kind] = it;
    const b = document.createElement("button");
    if (kind) b.className = kind;
    b.innerHTML = `<svg><use href="#${icon}"/></svg><span>${esc(label)}</span>${key ? `<kbd>${esc(key)}</kbd>` : ""}`;
    b.onclick = () => { closeCtx(); run(); };
    m.appendChild(b);
  });
  document.body.appendChild(m);
  // inside the window, also near its right and bottom edges
  m.style.left = Math.max(4, Math.min(x, window.innerWidth - m.offsetWidth - 6)) + "px";
  m.style.top = Math.max(4, Math.min(y, window.innerHeight - m.offsetHeight - 6)) + "px";
}

// where one writes: copy and paste (the window has no menu of its own for that)
const WRITING = "input:not([type=checkbox], [type=radio], [type=color], [type=range]), textarea, [contenteditable]";
function openTextCtx(e, el) {
  const own = el.matches("input, textarea"), can = !el.disabled && !el.readOnly;
  let from = null, to = null;                     // (a number has no selection to ask about)
  try { if (own) { from = el.selectionStart; to = el.selectionEnd; } } catch (x) { /* none */ }
  if (can && document.activeElement !== el) el.focus();
  const chosen = own ? from == null ? !!el.value : from !== to : !getSelection().isCollapsed;
  const all = () => { if (own) el.select(); else getSelection().selectAllChildren(el); };
  const back = () => { el.focus(); if (own && from != null) el.setSelectionRange(from, to); else if (own) el.select(); };
  const secret = el.type === "password";
  openCtx(e.clientX, e.clientY, "", [
    ...(chosen && !secret && can ? [["Taglia", "i-cut", "Ctrl+X", () => { back(); document.execCommand("cut"); }]] : []),
    ...(chosen && !secret ? [["Copia", "i-files", "Ctrl+C", () => { back(); document.execCommand("copy"); }]] : []),
    ...(can ? [["Incolla", "i-paste", "Ctrl+V", async () => {
      const t = await call("clipboard_text").catch(() => "");
      if (!t) return toast("Negli appunti non c'è testo da incollare.", "");
      back();
      document.execCommand("insertText", false, own && el.tagName === "INPUT" ? t.replace(/[\r\n]+/g, " ").trim() : t.replace(/\r\n/g, "\n"));
    }]] : []),
    ["Seleziona tutto", "i-check", "Ctrl+A", () => { el.focus(); all(); }],
  ], true);
  ctxField = el;
}

document.addEventListener("contextmenu", e => {
  if (e.target.closest(".ctx-menu")) return e.preventDefault();
  e.preventDefault();
  const field = e.target.closest(WRITING);
  if (field) return openTextCtx(e, field);
  if (!S.doc) return;
  const th = e.target.closest("#thumbs .thumb");
  const page = e.target.closest("#pages .page");
  if (th) {
    const i = +th.dataset.i;
    setCurrent(i);
    // the page is shown before it is changed: what happens to it is seen
    openCtx(e.clientX, e.clientY, `Pagina ${i + 1}`, CTX_THUMB.map(it => it === "-" ? it
      : [it[0], it[1], it[2], () => { goToPage(i, 0, true); it[3](); }, it[4]]));
  } else if (page) {
    const i = +page.dataset.i;
    setCurrent(i);
    openCtx(e.clientX, e.clientY, `Pagina ${i + 1}`, CTX_PAGE);
  }
});
document.addEventListener("mousedown", e => { if (!e.target.closest(".ctx-menu")) closeCtx(); }, true);
// Esc closes the menu alone, not the window or the text under it
window.addEventListener("keydown", e => {
  if (!$("#ctxMenu")) return;
  closeCtx();
  if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); }
}, true);
window.addEventListener("blur", closeCtx);
// the thumbnails scroll by themselves to the page just chosen with the right button
document.addEventListener("scroll", e => { if (e.target.id !== "thumbs" && !(ctxField && !e.target.contains(ctxField))) closeCtx(); }, true);
