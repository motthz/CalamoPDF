/* Calamo PDF Studio — choosing the text of the pages with the mouse and copying it (tool
   "Naviga"): word by word, in the order it is read, also from one page to the next */
"use strict";

// a, b: the words where the choice begins and ends, { i: page, k: word }; doc: of which document
const TX = { a: null, b: null, doc: 0 };
const txBefore = (p, q) => p.i < q.i || (p.i === q.i && p.k <= q.k);

function pageWords(P) {
  if (P.wordsV === P.v) return P.wordsJob;
  P.wordsV = P.v; P.words = null;
  return P.wordsJob = call("page_words", P.i).then(w => { if (!stale(P)) P.words = w; }).catch(() => { P.wordsV = -1; });
}
// the word under a point, or the nearest one: first the row, then the place on it
function wordAt(P, pt, near) {
  let best = -1, bd = Infinity;
  (P.words || []).forEach((w, k) => {
    const dx = Math.max(w[0] - pt.x, 0, pt.x - w[2]), dy = Math.max(w[1] - pt.y, 0, pt.y - w[3]);
    const d = dx + dy * 4;
    if (d < bd) { bd = d; best = k; }
  });
  return best >= 0 && (near || bd <= 2) ? best : -1;
}
function clearText() {
  if (!TX.a) return;
  TX.a = TX.b = null;
  $$(".txs").forEach(n => n.remove());
}
// the words chosen on a page: [first, last], null if none
function chosenOn(P) {
  if (!TX.a || !TX.b || TX.doc !== S.docGen || !P.words) return null;
  const [p, q] = txBefore(TX.a, TX.b) ? [TX.a, TX.b] : [TX.b, TX.a];
  if (P.i < p.i || P.i > q.i || !P.words.length) return null;
  return [P.i === p.i ? p.k : 0, P.i === q.i ? q.k : P.words.length - 1];
}
function drawText(P) {
  $$(".txs", P.overlay).forEach(n => n.remove());
  const r = S.tool === "view" && chosenOn(P);
  if (!r) return;
  // a row is one mark, the spaces between its words too
  const rows = [];
  P.words.slice(r[0], r[1] + 1).forEach(w => {
    const l = rows[rows.length - 1];
    if (l && l.n === w[5]) l.b = [Math.min(l.b[0], w[0]), Math.min(l.b[1], w[1]), Math.max(l.b[2], w[2]), Math.max(l.b[3], w[3])];
    else rows.push({ n: w[5], b: w.slice(0, 4) });
  });
  rows.forEach(l => {
    const d = document.createElement("div");
    d.className = "txs";
    Object.assign(d.style, box(l.b, scale(), 1));
    P.overlay.appendChild(d);
  });
}
function chosenText() {
  if (S.tool !== "view" || !TX.a) return "";
  return S.pages.map(P => {
    const r = chosenOn(P);
    if (!r) return null;
    let out = "", row = null;
    P.words.slice(r[0], r[1] + 1).forEach(w => { out += (row == null ? "" : row === w[5] ? " " : "\n") + w[4]; row = w[5]; });
    return out;
  }).filter(t => t != null).join("\n");
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {                                     // the window does not have the keyboard: the old way
    const t = document.createElement("textarea");
    t.value = text; t.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(t); t.select();
    document.execCommand("copy"); t.remove();
  }
  toast("Testo copiato", "ok");
}

function startText(P, e) {
  e.preventDefault();
  clearText();
  const wrap = $("#pages"), at = pagePoint(P, e), x0 = e.clientX, y0 = e.clientY, twice = e.detail === 2;
  let last = e, moved = false, timer = null;
  pageWords(P);
  const show = async () => {
    const r = wrap.getBoundingClientRect();
    const el = document.elementFromPoint(Math.min(Math.max(last.clientX, r.left + 2), r.right - 20), Math.min(Math.max(last.clientY, r.top + 2), r.bottom - 2));
    const page = el && el.closest("#pages .page"), Q = page ? S.pages[+page.dataset.i] : null;
    if (!Q) return;
    // the pages in between are read too
    const from = Math.min(P.i, Q.i), to = Math.max(P.i, Q.i), doc = S.docGen, pt = pagePoint(Q, last);
    await Promise.all(S.pages.slice(from, to + 1).map(pageWords));
    if (doc !== S.docGen || S.tool !== "view" || gone) return;
    const a = wordAt(P, at, true), b = wordAt(Q, pt, true);
    if (a < 0 || b < 0) return;
    TX.a = { i: P.i, k: a }; TX.b = { i: Q.i, k: b }; TX.doc = doc;
    S.pages.forEach(Q => { if (Q.words) drawText(Q); });
  };
  // past the edge of the window the pages scroll by themselves
  const roll = () => {
    const r = wrap.getBoundingClientRect();
    const d = last.clientY < r.top + 20 ? last.clientY - r.top - 20 : last.clientY > r.bottom - 20 ? last.clientY - r.bottom + 20 : 0;
    if (d) { wrap.scrollTop += Math.max(-40, Math.min(40, d)); show(); }
  };
  const move = ev => {
    last = ev;
    if (!moved && Math.abs(ev.clientX - x0) + Math.abs(ev.clientY - y0) < 4) return;
    if (!moved) { moved = true; arrived(); timer = setInterval(roll, 40); }
    show();
  };
  let gone = false;
  const quit = onEscape(() => { stop(); gone = true; clearText(); });
  const stop = () => { quit(); clearInterval(timer); window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
  const up = async () => {
    stop();
    if (moved) S.suppressClick = Date.now();
    await pageWords(P);
    if (twice && !moved && S.tool === "view") {      // a double click: the word under it
      const k = wordAt(P, at);
      if (k >= 0) { TX.a = TX.b = { i: P.i, k }; TX.doc = S.docGen; drawText(P); }
    }
    if (moved && P.words && !P.words.length)
      toast("In questa pagina non c'è testo da copiare: se è una scansione, premi “Leggi scrittura” e riprova.");
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

const _toolMouseDown3 = toolMouseDown;
toolMouseDown = function (P, e) {
  if (_toolMouseDown3(P, e)) return true;
  if (S.tool !== "view") return false;
  startText(P, e);
  return true;
};
// drawn again with the page; a page that changed has other words
const _drawExtras3 = drawExtras;
drawExtras = function (P, frag, s) {
  _drawExtras3(P, frag, s);
  if (S.tool !== "view") return clearText();
  if (P.wordsV !== P.v && chosenOn(P)) clearText();
  if (P.visible) pageWords(P);
  queueMicrotask(() => { if (!stale(P)) drawText(P); });      // once the caller has drawn the rest
};
// the pointer says where there is text
$("#pages").addEventListener("mousemove", e => {
  const page = e.target.closest(".page"), P = page && S.pages[+page.dataset.i];
  if (!P || e.buttons) return;
  P.overlay.style.cursor = S.tool === "view" && wordAt(P, pagePoint(P, e)) >= 0 ? "text" : "";
});
document.addEventListener("mousedown", e => { if (e.button === 0 && !e.target.closest(".page, .ctx-menu")) clearText(); });
document.addEventListener("keydown", e => {
  if (S.tool !== "view" || !S.doc || S.pres || topModal() || e.target.closest("input, textarea, select, [contenteditable]")) return;
  const k = e.key.toLowerCase();
  if (e.key === "Escape") return clearText();
  if (!e.ctrlKey || e.shiftKey || e.altKey) return;
  if (k === "c") {
    const t = chosenText();
    if (t) { e.preventDefault(); copyText(t); }
  } else if (k === "a") {                             // the whole page
    e.preventDefault();
    const P = S.pages[S.current];
    pageWords(P).then(() => {
      if (!P.words || !P.words.length || stale(P)) return;
      clearText();
      TX.a = { i: P.i, k: 0 }; TX.b = { i: P.i, k: P.words.length - 1 }; TX.doc = S.docGen;
      drawText(P);
    });
  }
});
