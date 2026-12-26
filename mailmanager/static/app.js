"use strict";
// Alle Inhalte aus E-Mails werden als Text eingefügt, nie als HTML. Bilder und Links aus E-Mails werden nicht geladen.
const $ = s => document.querySelector(s);
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false && x !== "").map(x => x instanceof Node ? x : String(x)));
  return e;
}
const SVG = "http://www.w3.org/2000/svg";
const icon = d => { const s = document.createElementNS(SVG, "svg"), p = document.createElementNS(SVG, "path"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", d); s.append(p); return s; };
const num = n => (n ?? 0).toLocaleString("de-DE");
const mails = n => n === 1 ? "1 E-Mail" : num(n) + " E-Mails";
const day = t => { if (!t) return "–"; const d = new Date(t * 1000), n = new Date(); return d.toDateString() === n.toDateString() ? d.toLocaleTimeString("de-DE", {timeStyle: "short"}) : d.toLocaleDateString("de-DE", {day: "2-digit", month: "2-digit", year: "2-digit"}); };
const time = t => t ? new Date(t * 1000).toLocaleString("de-DE", {dateStyle: "short", timeStyle: "short"}) : "noch nie";
const pct = c => Math.round((c || 0) * 100) + " %";
const subj = m => m.subject || "(ohne Betreff)";
let S = null, timer = null, viewNo = 0;

async function api(path, body, method) {
  const r = await fetch("/api/" + path, {method: method || (body === undefined ? "GET" : "POST"), headers: {"Content-Type": "application/json", "X-Mailmanager": "1"}, body: body === undefined ? undefined : JSON.stringify(body)})
    .catch(() => { throw new Error("Keine Verbindung zum Cloud-Dienst. Ob die letzte Aktion ausgeführt wurde, zeigt das Protokoll."); });
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) { S = null; clearTimeout(timer); gate(); throw new Error("Bitte anmelden"); }
  if (!r.ok) throw new Error(d.error || (r.status === 422 ? "Eingabe unvollständig" : "Interner Fehler, siehe Fehlerprotokoll"));
  return d;
}
let toastT;
function toast(t) { const e = $("#toast"); e.textContent = t; e.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => e.hidden = true, 5500); }
const act = fn => async ev => { const b = ev?.currentTarget; if (b?.tagName === "BUTTON") b.disabled = true; try { await fn(ev); } catch (e) { toast(e.message); } finally { if (b?.tagName === "BUTTON") b.disabled = false; } };
const btn = (t, fn, cls = "", extra = {}) => h("button", {class: cls, type: "button", onclick: act(fn), ...extra}, t);
function dialog(title, text, fields, ok, cls = "pri") {   // fields: [[name, label, value|optionen, attrs]]
  return new Promise(res => {
    const d = $("#dlg"), els = {};
    const f = h("form", {method: "dialog"}, h("h2", {}, title), text ? h("p", {}, text) : null, fields.map(([n, l, v, a]) => {
      els[n] = Array.isArray(v) ? h("select", {}, v.map(([x, t]) => h("option", {value: x}, t))) : typeof v === "boolean" ? h("input", {type: "checkbox", checked: v}) : h("input", {value: v || "", autocapitalize: "sentences", ...a});
      return typeof v === "boolean" ? h("label", {class: "item"}, h("span", {class: "t"}, l), els[n]) : h("label", {class: "f"}, h("span", {}, l), els[n]);
    }), h("button", {class: cls + " wide", value: "ok"}, ok), h("button", {class: "wide", type: "button", onclick: () => d.close("")}, "Abbrechen"));
    d.replaceChildren(f); d.returnValue = "";
    d.onclose = () => res(d.returnValue === "ok" ? Object.fromEntries(Object.entries(els).map(([k, e]) => [k, e.type === "checkbox" ? e.checked : e.value.trim()])) : null);
    d.showModal();
  });
}
const ask = (t, x, ok, cls) => dialog(t, x, [], ok, cls);
const go = to => { location.hash = to; };
const list = (...i) => h("ul", {class: "list"}, i.flat(9).filter(Boolean).map(x => h("li", {}, x)));
const link = (t, to, r, sub) => h("a", {class: "item go", href: "#" + to}, h("span", {class: "t"}, t, sub ? h("span", {class: "sub"}, sub) : null), r !== undefined && r !== null ? h("span", {class: "r"}, r) : null);
const note = (...t) => h("div", {class: "card mute"}, t);
const head = (t, s, back) => [back ? h("button", {class: "back", onclick: () => history.length > 1 ? history.back() : go(back)}, "‹ Zurück") : null, h("h1", {}, t), s ? h("p", {class: "mute"}, s) : null];
const label = k => S.categories.find(c => c.key === k)?.label || k;
const params = () => new URLSearchParams(location.hash.split("?")[1] || "");

const PAGES = {heute: home, mails: inbox, mail, ordner: folderView, protokoll: log, aktion: action, aufraeumen: tidy, sortieren: sorting, loeschen: cleanup, papierkorb: trash, mehr: more, struktur: structure,
  ki: ai, absender: senders, automatik: automation, einstellungen: settings, sicherheit: security, fehler: errors};
const TABS = [["heute", "Übersicht", "M4 11l8-7 8 7v9h-5v-6H9v6H4z"], ["mails", "E-Mails", "M3 6h18v12H3zM3 7l9 7 9-7"], ["aufraeumen", "Aufräumen", "M4 7h11M4 12h7M4 17h9M18 6v12M15 15l3 3 3-3"], ["protokoll", "Protokoll", "M12 7v5l3 2M12 3a9 9 0 1 1-8 5M4 3v5h5"], ["mehr", "Mehr", "M5 12h.01M12 12h.01M19 12h.01"]];
const PARENT = {mail: "mails", ordner: "mails", aktion: "protokoll", sortieren: "aufraeumen", loeschen: "aufraeumen", papierkorb: "aufraeumen", struktur: "mehr", ki: "mehr", absender: "mehr", automatik: "mehr", einstellungen: "mehr", sicherheit: "mehr", fehler: "mehr"};
const page = () => { const p = location.hash.slice(1).split("?")[0]; return PAGES[p] ? p : "heute"; };

let hidden = null, wasRunning = false;
async function refresh() {
  S = await api("status");
  const cur = PARENT[page()] || page();
  $("#nav").hidden = false;
  $("#nav").replaceChildren(...TABS.map(([k, t, d]) => h("a", {href: "#" + k, class: k === cur ? "on" : "", ...(k === cur ? {"aria-current": "page"} : {})}, icon(d), t, k === "mails" && S.counts.review ? h("i", {title: "zu prüfen"}, S.counts.review > 99 ? "99+" : S.counts.review) : null)));
  const j = S.job, e = $("#job"), id = j && j.started + j.name; e.hidden = !j || hidden === id; if (e.hidden) return;
  const run = j.state === "läuft"; e.className = j.state === "fehler" ? "err" : "";
  e.replaceChildren(h("div", {class: "row"}, h("div", {}, h("b", {}, j.name + ": "), j.message, run && j.total ? ` ${num(j.done)} von ${num(j.total)}` : ""), run ? btn("Stopp", () => api("job/cancel", {})) : btn("OK", () => { hidden = id; e.hidden = true; })), run ? h("progress", j.total ? {max: j.total, value: j.done} : {}) : "");
}
async function tick() {
  clearTimeout(timer);
  if (!S) return;
  if (!document.hidden) try { await refresh(); const run = S.job?.state === "läuft"; if (wasRunning && !run) render(); wasRunning = run; } catch (e) { if (S) toast(e.message); }
  if (S) timer = setTimeout(tick, wasRunning ? 1200 : 8000);
}
const job = async (p, b = {}) => { hidden = null; await api(p, b); wasRunning = true; await tick(); };
async function render(ev) {
  const no = ++viewNo, p = page();
  try {
    await refresh();
    const v = !S.connected && !["einstellungen", "sicherheit", "protokoll", "fehler", "mehr"].includes(p) ? connectView() : await PAGES[p]();
    if (no === viewNo) { $("#view").replaceChildren(...[v].flat(9).filter(Boolean)); if (ev?.type === "hashchange") scrollTo(0, 0); }
  } catch (e) { if (no === viewNo && S) $("#view").replaceChildren(...head("Hinweis").filter(Boolean), note(e.message), btn("Erneut versuchen", render, "wide")); else if (!S && $("#nav").hidden) toast(e.message); }
}

// --- Zugang ---
async function gate() {
  $("#nav").hidden = true; $("#job").hidden = true;
  let s; try { s = await (await fetch("/api/session")).json(); } catch { $("#view").replaceChildren(h("h1", {}, "Keine Verbindung"), note("Der Cloud-Dienst ist gerade nicht erreichbar. Er arbeitet unabhängig von deinem iPhone weiter."), btn("Erneut versuchen", gate, "pri wide")); return; }
  if (s.ok) { await render(); return tick(); }
  const pw = h("input", {type: "password", autocomplete: s.configured ? "current-password" : "new-password", required: true, minLength: s.configured ? 1 : 12}), code = h("input", {autocomplete: "off", autocapitalize: "characters", required: true}), user = h("input", {type: "text", autocomplete: "username", value: "mailmanager", hidden: true});
  const b = h("button", {class: "pri wide"}, s.configured ? "Anmelden" : "App einrichten");
  $("#view").replaceChildren(h("h1", {}, s.configured ? "Anmelden" : "Willkommen"), h("p", {class: "mute"}, s.configured ? "Mit deinem App-Passwort." : "Lege ein eigenes App-Passwort fest, nicht dein GMX-Passwort. Dein iPhone kann es für Face ID speichern."),
    h("form", {class: "card", onsubmit: async ev => { ev.preventDefault(); b.disabled = true; try { await api(s.configured ? "login" : "setup", s.configured ? {password: pw.value} : {code: code.value, password: pw.value}); await render(); tick(); } catch (e) { toast(e.message); } b.disabled = false; }},
      user, s.configured ? null : h("label", {class: "f"}, h("span", {}, "Einrichtungscode"), code), h("label", {class: "f"}, h("span", {}, s.configured ? "App-Passwort" : "Neues App-Passwort, mindestens 12 Zeichen"), pw), b));
}
const connectView = () => {
  const m = h("input", {type: "email", autocomplete: "off", placeholder: "name@gmx.de", required: true, value: S.email || ""}), p = h("input", {type: "password", autocomplete: "off", required: true}), b = h("button", {class: "pri wide"}, "Mit GMX verbinden");
  return [head("GMX verbinden", "Es wird nichts verschoben, bevor du die Vorschau bestätigst."),
    h("div", {class: "card"}, h("b", {}, "Vorher einmalig bei GMX freischalten"), h("ol", {class: "steps"}, h("li", {}, "In Safari auf gmx.net anmelden. Unter E-Mail → Einstellungen → „POP3 & IMAP“ den Zugriff erlauben. Er ist standardmäßig ausgeschaltet."), h("li", {}, "Bei aktiver Zwei-Faktor-Anmeldung in den GMX-Sicherheitseinstellungen ein anwendungsspezifisches Passwort erstellen und hier eintragen."))),
    h("form", {class: "card", onsubmit: async ev => { ev.preventDefault(); b.disabled = true; b.textContent = "Verbinde …"; try { const d = await api("connect", {email: m.value, password: p.value}); toast(`Verbunden, ${d.folders} Ordner gefunden.`); await job("scan"); go("heute"); render(); } catch (e) { toast(e.message); } b.disabled = false; b.textContent = "Mit GMX verbinden"; }},
      h("label", {class: "f"}, h("span", {}, "GMX-Adresse"), m), h("label", {class: "f"}, h("span", {}, "GMX-Passwort"), p), h("p", {class: "small mute"}, "Wird verschlüsselt auf deinem eigenen Cloud-Server gespeichert, damit der Dienst ohne dein iPhone arbeiten kann."), b)];
};

// --- Übersicht ---
async function home() {
  const [o, acts] = await Promise.all([api("overview"), api("actions?origin=Automatik")]), c = S.counts, m = S.monitor, max = S.by_category[0]?.n || 1;
  const T = (n, t, to) => h("a", {href: "#" + to}, h("b", {}, num(n)), h("span", {}, t));
  const cta = (t, x, b) => h("div", {class: "card act"}, h("b", {}, t), h("p", {}, x), b), A = (t, to) => h("a", {class: "btn pri wide", href: "#" + to}, t);
  const next = !c.total ? cta("Postfach analysieren", "Dabei wird nur gelesen, nichts verändert.", btn("Analyse starten", () => job("scan"), "pri wide"))
    : !c.folders ? cta("Ordner ansehen", "Aus deinen E-Mails entsteht eine passende Struktur.", A("Vorschlag ansehen", "struktur"))
    : !S.settings.auto_sort ? cta("Automatik einschalten", "Neue E-Mails werden dann auch bei ausgeschaltetem iPhone einsortiert.", A("Zur Automatik", "automatik"))
    : o.sortable ? cta(`${mails(o.sortable)} einsortieren`, "Vorschau ansehen und bestätigen.", A("Vorschau ansehen", "sortieren")) : null;
  const live = m.state === "aktiv";
  return [head("Übersicht", S.email),
    m.error || S.auth_failed ? h("div", {class: "card"}, h("b", {}, "Die Überwachung ist gestört"), h("p", {}, m.error), S.auth_failed ? h("a", {class: "btn wide", href: "#einstellungen"}, "Zugangsdaten prüfen") : null) : null, next,
    list(h("a", {class: "item go", href: "#automatik"}, h("span", {class: "t"}, live ? (S.settings.auto_sort ? "Automatik läuft" : "Überwachung läuft, verschiebt nichts") : "Überwachung: " + m.state, h("span", {class: "sub"}, "Letzte Prüfung: " + time(m.last_check))), h("span", {class: "tag " + (live ? "good" : "warn")}, live ? "in Ordnung" : "inaktiv"))),
    h("div", {class: "stats"}, T(c.review, "zu prüfen", "mails?flt=review"), T(c.important, "wichtig", "mails?flt=important"), T(c.new, "neu", "mails?flt=new"), T(c.total, "analysiert", "mails"), T(c.ads + c.newsletter, "Werbung, Newsletter", "mails?category=werbung"), T(c.spam, "Spam und Betrug", "mails?category=spam"), T(o.sortable, "sortierbar", "sortieren"), T(c.protected, "geschützt", "mails?flt=protected")),
    h("h2", {}, "Zuletzt von der KI erledigt"), acts.length ? list(acts.slice(0, 4).map(actionRow)) : note("Noch keine automatischen Aktionen."),
    S.by_category.length ? [h("h2", {}, "Nach Kategorie"), h("div", {class: "card bars"}, S.by_category.map(x => { const s = document.createElementNS(SVG, "svg"), r = document.createElementNS(SVG, "rect"); r.setAttribute("height", 12); r.setAttribute("rx", 4); r.setAttribute("width", Math.max(1, 100 * x.n / max) + "%"); s.append(r); s.setAttribute("aria-hidden", "true"); return [h("a", {href: "#mails?category=" + encodeURIComponent(x.key)}, x.label), s, h("span", {}, num(x.n))]; }))] : null,
    btn("Postfach neu analysieren", () => job("scan"), "wide"), h("p", {class: "small mute"}, "Letzte vollständige Analyse: " + time(S.last_scan))];
}

// --- E-Mails ---
const tags = m => [m.review ? h("span", {class: "tag warn"}, "prüfen") : null, m.important ? h("span", {class: "tag warn"}, "★ wichtig") : null, m.protected ? h("span", {class: "tag good"}, "geschützt") : null, h("span", {class: "tag"}, label(m.category)), h("span", {class: "tag"}, m.path === "INBOX" ? "Posteingang" : m.path)];
const mailRow = m => h("a", {class: "item mail" + (m.seen ? "" : " unread"), href: "#mail?id=" + m.id, "aria-label": `${m.seen ? "" : "Ungelesen: "}${m.from_name || m.from_addr}, ${subj(m)}`}, h("span", {class: "t"}, h("b", {class: "one"}, m.from_name || m.from_addr), h("span", {class: "one"}, subj(m)), tags(m)), h("span", {class: "r"}, day(m.date)));
let cache = {};
async function inbox() {
  const p = params(), set = o => { const q = new URLSearchParams(); for (const [k, v] of Object.entries({q: p.get("q"), folder: p.get("folder"), ...o})) if (v) q.set(k, v); go("mails" + (String(q) ? "?" + q : "")); };
  const all = !p.get("flt") && !p.get("category") && !p.get("folder") && !p.get("q"), q = new URLSearchParams(p);
  if (all) q.set("folder", "INBOX"); if (p.get("folder") === "*") q.delete("folder");
  const d = await api("messages?" + q), ul = list(d.items.map(mailRow)); d.items.forEach(m => cache[m.id] = m);
  let pg = 0; const morebtn = btn("Weitere laden", async () => { q.set("page", ++pg); const x = await api("messages?" + q); x.items.forEach(m => { cache[m.id] = m; ul.append(h("li", {}, mailRow(m))); }); morebtn.hidden = (pg + 1) * 50 >= x.total; }, "wide", {hidden: d.total <= 50});
  const chip = (t, o, on) => h("button", {type: "button", "aria-pressed": String(on), onclick: () => set(o)}, t);
  const f = p.get("folder"), title = f && f !== "*" ? (d.folders.find(x => x.name === f)?.path || f) : p.get("category") ? label(p.get("category")) : {review: "Zu prüfen", important: "Wichtig", new: "Neue E-Mails", protected: "Geschützt"}[p.get("flt")] || (all ? "Posteingang" : "Alle E-Mails");
  return [head(title === "INBOX" ? "Posteingang" : title, mails(d.total) + (p.get("flt") === "review" ? ". Hier ist sich die KI nicht sicher. Diese E-Mails werden nie zum Löschen vorgeschlagen." : "")),
    h("input", {type: "search", placeholder: "Absender oder Betreff", "aria-label": "Suchen", value: p.get("q") || "", onchange: e => set({q: e.target.value, folder: f || "*", flt: p.get("flt"), category: p.get("category")})}),
    h("div", {class: "chips"}, chip("Posteingang", {folder: "", q: ""}, all), chip("Zu prüfen", {flt: "review", folder: ""}, p.get("flt") === "review"), chip("Wichtig", {flt: "important", folder: ""}, p.get("flt") === "important"), chip("Neu", {flt: "new", folder: ""}, p.get("flt") === "new"), chip("Alle", {folder: "*"}, f === "*")),
    list(link("Alle Ordner", "ordner", d.folders.length)), d.items.length ? ul : note("Hier ist nichts."), morebtn,
    p.get("flt") === "new" && d.total ? btn("Alle als angesehen markieren", async () => { await api("new/seen", {}); render(); }, "wide") : null];
}
async function folderView() {
  const d = await api("messages");
  return [head("Ordner", "Stand der letzten Analyse", "mails"), list(d.folders.map(f => link(f.name === "INBOX" ? "Posteingang" : f.path, "mails?folder=" + encodeURIComponent(f.name), num(f.n)))), list(link("Papierkorb", "papierkorb"), link("Ordnerstruktur bearbeiten", "struktur"))];
}
async function mail() {
  const id = +params().get("id"), m = await api("messages/" + id), hist = await api(`messages/${id}/history`);
  const text = h("div", {class: "card body"}, "Lade Text …");
  api(`messages/${id}/body`).then(b => text.replaceChildren(b.text || "(kein Text)", b.attachments.length ? h("p", {class: "mute small"}, "\nAnhänge (in GMX öffnen): " + b.attachments.join(", ")) : "")).catch(e => text.replaceChildren(e.message));
  const fb = async (b, t) => { const r = await api(`messages/${id}/feedback`, b); toast(t + (r.changed > 1 ? ` ${mails(r.changed - 1)} wurden ebenfalls neu eingestuft.` : "") + (r.new_rule ? " Daraus entstand eine neue Regel." : "")); render(); };
  const mv = (to, done) => async () => { const r = await api(`messages/${id}/move`, {to}); toast(done(r.folder)); render(); };
  const inb = m.folder === "INBOX";
  return [head(subj(m), null, "mails"), h("p", {}, h("b", {}, m.from_name || m.from_addr), h("span", {class: "sub"}, m.from_addr + ", " + time(m.date))), h("p", {}, tags(m)),
    inb ? null : btn("Zurück in den Posteingang", mv("inbox", () => "Von GMX bestätigt: liegt wieder im Posteingang."), "pri wide"), text,
    h("h2", {}, "Einschätzung der KI"), h("div", {class: "card"}, h("p", {}, `${m.decided_by}, Sicherheit ${pct(m.confidence)}: ${m.reason}`, m.also.length ? ` Passt auch zu: ${m.also.map(label).join(", ")}.` : ""),
      h("label", {class: "f"}, h("span", {}, "Kategorie korrigieren, daraus wird gelernt"), h("select", {onchange: act(e => fb({category: e.target.value}, "Gemerkt."))}, S.categories.map(c => h("option", {value: c.key, selected: c.key === m.category}, c.label)))),
      h("div", {class: "row"}, btn(m.important ? "Nicht wichtig" : "★ Wichtig", () => fb({important: !m.important}, "Gemerkt.")), btn("In passenden Ordner", mv("target", f => `Von GMX bestätigt: liegt jetzt in „${f}“.`)))),
    h("h2", {}, "Was ist mit dieser E-Mail passiert?"), hist.length ? list(hist.map(x => h("div", {class: "item"}, h("span", {class: "t"}, `${x.kind}: ${place(x.from)} → ${place(x.to)}`, h("span", {class: "sub"}, `${time(x.ts)}, ${x.origin === "Automatik" ? "automatisch" : "von dir ausgelöst"}${x.reason ? ". Grund: " + x.reason : ""}`), state(x))))) : note("Sie wurde nie von der App verschoben."),
    btn("In den Papierkorb legen", async () => { if (await ask("In den Papierkorb legen?", (m.protected ? "Achtung: Diese E-Mail ist als wichtig oder unklar geschützt. " : "") + "Sie wird nicht endgültig gelöscht und lässt sich über das Protokoll zurückholen.", "In den Papierkorb", "bad")) { await api(`messages/${id}/move`, {to: "trash"}); toast("Von GMX bestätigt: liegt im Papierkorb."); go("mails"); } }, "bad wide")];
}
const place = f => f === "INBOX" ? "Posteingang" : f || "gelöscht";
const state = x => x.undone ? h("span", {class: "tag"}, "zurückgelegt") : h("span", {class: "tag " + (x.state === "bestätigt" ? "good" : "bad")}, x.state === "bestätigt" ? "von GMX bestätigt" : "nicht bestätigt");

// --- Protokoll ---
const actionRow = a => { const t = h("span", {class: "t"}, h("b", {}, a.kind), h("span", {class: "sub"}, `${a.summary}${a.undoable ? `, ${mails(a.count)}` : ""}`), h("span", {class: "sub"}, `${time(a.ts)}, ${a.origin === "Automatik" ? "automatisch" : "von dir"}`), a.undone ? h("span", {class: "tag"}, "rückgängig gemacht") : null, a.open ? h("span", {class: "tag bad"}, `${num(a.open)} nicht bestätigt`) : null); return a.undoable || a.kind === "Endgültig gelöscht" ? h("a", {class: "item go", href: "#aktion?id=" + a.id}, t) : h("div", {class: "item"}, t); };
async function log() {
  const o = params().get("wer") || "", l = await api("actions?origin=" + encodeURIComponent(o)), ul = list(l.map(actionRow));
  const chip = (t, v) => h("button", {type: "button", "aria-pressed": String(o === v), onclick: () => go("protokoll" + (v ? "?wer=" + v : ""))}, t);
  const b = btn("Ältere laden", async () => { const x = await api(`actions?origin=${encodeURIComponent(o)}&before=${l.at(-1).id}`); l.push(...x); ul.append(...x.map(a => h("li", {}, actionRow(a)))); b.hidden = x.length < 100; }, "wide", {hidden: l.length < 100});
  return [head("Protokoll", "Jede Aktion mit deinen E-Mails. „Bestätigt“ heißt: Die App hat bei GMX nachgesehen."), h("div", {class: "chips"}, chip("Alles", ""), chip("Automatisch", "Automatik"), chip("Von dir", "Nutzer")), l.length ? ul : note("Noch keine Aktionen."), b];
}
async function action() {
  const id = +params().get("id"), [a, it] = await Promise.all([api("actions?before=" + (id + 1)).then(l => l[0]), api("actions/" + id)]);
  return [head(a.kind, `${a.summary}. ${time(a.ts)}, ${a.origin === "Automatik" ? "automatisch" : "von dir ausgelöst"}`, "protokoll"),
    a.undoable && !a.undone ? btn("Alles zurücklegen", async () => { if (await ask("Alles zurücklegen?", `${mails(a.count)} kommen in den vorherigen Ordner zurück.`, "Zurücklegen")) await job(`actions/${id}/undo`); }, "pri wide") : null,
    list(it.map(i => { const t = h("span", {class: "t"}, subj(i), h("span", {class: "sub"}, `${place(i.from)} → ${place(i.to)}${i.reason ? ". Grund: " + i.reason : ""}`), state(i)); return i.id ? h("a", {class: "item go", href: "#mail?id=" + i.id}, t) : h("div", {class: "item"}, t); })), it.length >= 500 ? note("Es werden die ersten 500 angezeigt.") : null];
}

// --- Aufräumen ---
async function tidy() {
  const o = await api("overview");
  return [head("Aufräumen", "Du siehst immer zuerst eine Vorschau."), list(link("Sortieren", "sortieren", num(o.sortable), "E-Mails in passende Ordner legen"), link("Löschkandidaten", "loeschen", num(o.candidates), "Werbung, Newsletter, Altes. Geht in den Papierkorb."), link("Papierkorb", "papierkorb", null, "Zurückholen oder endgültig löschen")),
    list(link(S.review_folder, "mails?flt=review", num(S.counts.review), "Unklare E-Mails, bitte ansehen"), link("Spam und Betrug", "mails?category=spam", num(S.counts.spam), `Wird in „${S.spam_folder}“ gesammelt und bleibt abrufbar`))];
}
function picker(groups, pick, row, unit) {      // groups: [{title, hint, items, val}]
  const upd = [];
  const el = groups.map(g => {
    const ok = g.items.filter(i => i.selectable !== false), boxes = new Map(), box = h("div");
    const all = h("input", {type: "checkbox", disabled: !ok.length, "aria-label": g.title + " auswählen", onchange: () => { ok.forEach(i => all.checked ? pick.set(i.id, g.val) : pick.delete(i.id)); boxes.forEach((b, i) => b.checked = pick.has(i)); sync(); }});
    const st = () => { const k = ok.filter(i => pick.has(i.id)).length; all.checked = k > 0 && k === ok.length; all.indeterminate = k > 0 && k < ok.length; };
    upd.push(st); let shown = 0;
    const fill = () => { const part = g.items.slice(shown, shown + 50); shown += part.length; box.append(h("ul", {class: "list"}, part.map(i => { const b = h("input", {type: "checkbox", disabled: i.selectable === false, checked: pick.has(i.id), "aria-label": subj(i), onchange: () => { b.checked ? pick.set(i.id, g.val) : pick.delete(i.id); sync(); }}); boxes.set(i.id, b); return h("li", {}, h("div", {class: "item mail"}, b, row(i, g))); }))); moreb.hidden = shown >= g.items.length; };
    const moreb = btn("Weitere anzeigen", fill, "wide", {hidden: true});
    const ex = btn("Ansehen", () => { if (box.firstChild) { box.replaceChildren(); boxes.clear(); shown = 0; moreb.hidden = true; ex.textContent = "Ansehen"; } else { fill(); ex.textContent = "Einklappen"; } });
    return h("div", {}, h("div", {class: "card"}, h("label", {class: "row"}, all, h("b", {class: "t"}, g.title), h("span", {class: "mute"}, mails(g.items.length))), h("p", {class: "sub"}, g.hint || "z. B. " + g.items.slice(0, 3).map(subj).join(" · ")), h("div", {class: "row"}, ex)), box, moreb);
  });
  const cnt = h("b"), sync = () => { upd.forEach(f => f()); cnt.textContent = mails(pick.size) + " " + unit; }; sync();
  return [el, cnt, sync];
}
async function sorting() {
  const d = await api("sort"), pick = new Map(); d.groups.forEach(g => g.items.forEach(i => pick.set(i.id, g.path)));
  const [el, cnt] = picker(d.groups.map(g => ({title: g.path, items: g.items, val: g.path, hint: g.path === S.review_folder ? "Bedeutung unklar. Diese E-Mails sind geschützt und warten hier auf dich." : g.path === S.spam_folder ? "Erkannter Spam. Wird nicht gelöscht und bleibt abrufbar." : null})), pick,
    i => h("a", {class: "t", href: "#mail?id=" + i.id}, h("b", {class: "one"}, i.from), h("span", {}, subj(i)), h("span", {class: "sub"}, `${day(i.date)}, bisher: ${place(i.current)}. ${pct(i.confidence)}: ${i.reason}`)), "ausgewählt");
  return [head("Sortieren", "Vorschau. Verschoben wird erst, wenn du bestätigst.", "aufraeumen"),
    h("label", {class: "f"}, h("span", {}, "Umfang"), h("select", {onchange: act(async e => { await api("settings", {sort_scope: e.target.value}); render(); })}, [["inbox", "Posteingang und Prüfordner"], ["all", "Alle Ordner, auch bereits abgelegte"]].map(([v, t]) => h("option", {value: v, selected: S.settings.sort_scope === v}, t)))),
    d.groups.length ? [el, h("div", {class: "card act"}, h("p", {}, cnt), btn("Jetzt einsortieren", async () => { if (!pick.size) throw new Error("Nichts ausgewählt."); if (await ask("E-Mails verschieben?", `${mails(pick.size)} werden in die gezeigten Ordner verschoben. Über das Protokoll kannst du alles zurücklegen.`, "Verschieben")) await job("sort", {items: Object.fromEntries(pick), confirm: true}); }, "pri wide"))] : note(S.counts.folders ? "Alles ist einsortiert." : ["Zuerst die Ordnerstruktur bestätigen. ", h("a", {href: "#struktur"}, "Vorschlag ansehen")]),
    h("p", {class: "small mute"}, `${num(d.in_place)} liegen bereits richtig, ${num(d.no_folder)} haben keinen passenden Ordner und bleiben liegen.`)];
}
async function cleanup() {
  const d = await api("cleanup"), pick = new Map(d.items.filter(i => i.preselect).map(i => [i.id, 1]));
  const fb = (i, t, c) => btn(t, async () => { await api(`messages/${i.id}/feedback`, c); toast("Gemerkt."); render(); });
  const [el, cnt] = picker(Object.entries(d.kinds).map(([k, t]) => ({title: t, items: d.items.filter(i => i.kind === k), val: 1})).filter(g => g.items.length), pick,
    i => h("div", {class: "t"}, h("a", {href: "#mail?id=" + i.id}, h("b", {class: "one"}, i.from), h("span", {}, subj(i))), h("span", {class: "sub"}, `${day(i.date)}, ${place(i.path)}. ${i.why}`), i.selectable ? (i.kind === "duplicate" ? null : h("div", {class: "row"}, fb(i, "Behalten", {important: true}))) : h("div", {class: "row"}, fb(i, "Ist Spam", {category: "spam"}), fb(i, "Kein Spam", {category: "sonstiges", important: true}))), "ausgewählt");
  return [head("Löschkandidaten", "Rechnungen, Verträge, Abos, Entgelt, Bank, Versicherung und Persönliches werden nicht vorgeschlagen. Sehr alte Bestellungen, Reisen und Unklares stehen ohne Haken in einer eigenen Gruppe.", "aufraeumen"),
    d.items.length ? [el, h("div", {class: "card act"}, h("p", {}, cnt), btn("In den Papierkorb legen", async () => { if (!pick.size) throw new Error("Nichts ausgewählt."); if (await ask("In den Papierkorb legen?", `${mails(pick.size)} werden in den GMX-Papierkorb gelegt, nicht endgültig gelöscht. Zurückholen geht, solange GMX den Papierkorb nicht geleert hat.`, "In den Papierkorb", "bad")) await job("cleanup", {ids: [...pick.keys()], confirm: true}); }, "bad wide"))] : note("Zurzeit gibt es keine Löschkandidaten.")];
}
async function trash() {
  const l = (await api("trash")).map(i => ({...i, id: i.uid})), pick = new Map();
  const g = [["Vermutlich entbehrlich", l.filter(i => !i.careful)], ["Vorsicht: möglicherweise wichtig", l.filter(i => i.careful)]].filter(x => x[1].length).map(([title, items]) => ({title, items, val: 1}));
  const [el, cnt] = picker(g, pick, i => h("div", {class: "t"}, h("b", {class: "one"}, i.from), h("span", {}, subj(i)), h("span", {class: "sub"}, day(i.date))), "ausgewählt");
  return [head("Papierkorb", "Die letzten 100 E-Mails im GMX-Papierkorb. Zurückholen geht über Protokoll → Bereinigen.", "aufraeumen"),
    l.length ? [el, h("div", {class: "card"}, h("p", {}, cnt), h("p", {class: "small mute"}, "Endgültiges Löschen kannst nur du hier auslösen. Die KI hat dafür keine Funktion."), btn("Endgültig löschen …", async () => {
      if (!pick.size) throw new Error("Nichts ausgewählt.");
      const p = await api("trash/prepare", {uids: [...pick.keys()]});
      const r = await dialog(`${mails(p.count)} endgültig löschen?`, `Das lässt sich nicht rückgängig machen.${p.careful ? ` ${num(p.careful)} davon sind möglicherweise wichtig!` : ""}`, [["word", `Zum Bestätigen ${p.word} eintippen`, "", {autocomplete: "off", autocapitalize: "characters"}]], "Endgültig löschen", "bad");
      if (r) { const x = await api("trash/purge", {token: p.token, word: r.word}); toast(`${mails(x.deleted)} endgültig gelöscht, von GMX bestätigt.` + (x.failed ? ` ${num(x.failed)} wurden nicht gelöscht.` : "")); render(); } }, "bad wide"))] : note("Der Papierkorb ist leer.")];
}

// --- Mehr ---
async function more() {
  return [head("Mehr"), list(link("Automatik", "automatik", S.settings.auto_sort && S.settings.monitor ? "an" : "aus"), link("Ordnerstruktur", "struktur", num(S.counts.folders)), link("KI-Analyse und Regeln", "ki"), link("Absender", "absender")),
    list(link("Einstellungen", "einstellungen"), link("Sicherheit und Berechtigungen", "sicherheit"), link("Fehlerprotokoll", "fehler", S.counts.errors ? num(S.counts.errors) + " heute" : null)), h("p", {class: "small mute"}, "Version " + S.version)];
}
async function structure() {
  const all = await api("folders"), open = all.filter(f => !f.active), on = all.filter(f => f.active), chosen = new Set(open.map(f => f.id));
  const edit = f => async () => {
    const o = all.filter(x => x.id !== f.id && (x.active || !f.active));
    const r = await dialog(f.path, null, [["what", "Was möchtest du tun?", [["rename", "Umbenennen"], ...(o.length ? [["merge", "Mit anderem Ordner zusammenführen"]] : []), ["drop", "Aus der Struktur entfernen (GMX-Ordner bleibt)"]]]], "Weiter"); if (!r) return;
    if (r.what === "rename") { const x = await dialog("Umbenennen", null, [["path", "Neuer Name, Unterordner mit /", f.path]], "Umbenennen"); if (x) await api(`folders/${f.id}/rename`, x); }
    else if (r.what === "merge") { const x = await dialog("Zusammenführen", `E-Mails aus „${f.path}“ werden in den gewählten Ordner verschoben.`, [["into", "Zielordner", o.map(y => [y.id, y.path])]], "Zusammenführen"); if (x) return job(`folders/${f.id}/merge`, {into: +x.into}); }
    else await api("folders/" + f.id, undefined, "DELETE");
    render(); };
  const row = f => h("div", {class: "item mail"}, f.active ? null : h("input", {type: "checkbox", checked: true, "aria-label": f.path, onchange: e => e.target.checked ? chosen.add(f.id) : chosen.delete(f.id)}), h("div", {class: "t"}, h("b", {}, f.path), h("span", {class: "sub"}, `${mails(f.count)}. ${f.maps.join(", ") || "keine Kategorie"}`), f.note ? h("span", {class: "sub"}, f.note) : null, f.examples.length ? h("span", {class: "sub"}, "z. B. " + f.examples.join(" · ")) : null), btn("Ändern", edit(f)));
  return [head("Ordnerstruktur", "Aus deinen E-Mails abgeleitet. In GMX entsteht erst nach deiner Bestätigung etwas.", "mehr"),
    open.length ? [h("h2", {}, "Vorschlag"), list(open.map(row)), h("div", {class: "card act"}, h("p", {}, `Zusätzlich entstehen „${S.review_folder}“ für unklare E-Mails und „${S.spam_folder}“ für erkannten Spam.`), btn("Ausgewählte Ordner anlegen", async () => { const r = await api("folders/apply", {ids: [...chosen]}); toast(`${num(r.created)} Ordner in GMX angelegt.`); go("sortieren"); }, "pri wide"))] : null,
    on.length ? [h("h2", {}, "Bestätigt"), list(on.map(row))] : null, btn(on.length ? "Neue Ordner vorschlagen" : "Struktur vorschlagen", async () => { const r = await api("folders/propose", {}); if (!r.some(f => !f.active)) toast("Keine neuen Ordner nötig."); render(); }, open.length ? "wide" : "pri wide", {disabled: !S.counts.total}),
    btn("Eigenen Ordner hinzufügen", async () => { const r = await dialog("Ordner hinzufügen", null, [["path", "Name, Unterordner mit /", ""], ["category", "Für diese Kategorie", [["", "keine"], ...S.categories.map(c => [c.key, c.label])]]], "Hinzufügen"); if (r) { await api("folders/add", r); render(); } }, "wide")];
}
async function ai() {
  const [o, rules] = await Promise.all([api("overview"), api("rules")]), s = S.settings, cl = s.ai_provider === "claude";
  return [head("KI-Analyse", "So kommen die Einordnungen zustande.", "mehr"),
    h("div", {class: "card"}, h("b", {}, cl ? "Eigene Analyse plus " + S.claude_models[s.claude_model] : "Eigene Analyse auf deinem Server"), h("p", {}, cl ? `Das Sprachmodell hat ${mails(S.counts.llm)} gelesen, ${num(o.ai_pending)} stehen an${s.ai_scope === "uncertain" ? " (nur unklare)" : ""}.` : "Bewertet Betreff, Text, Anhänge und Links und lernt aus deinen Korrekturen. Sie erkennt Muster, versteht Zusammenhänge aber nicht wie ein Sprachmodell. Unklares landet deshalb häufiger in der Prüfung."),
      cl ? btn("Anstehende E-Mails lesen lassen", async () => { if (await ask("An Anthropic übertragen?", `Gekürzte Texte von ${mails(o.ai_pending)} werden übertragen. Das kostet Guthaben auf deinem API-Konto.`, "Übertragen")) await job("ai/run"); }, "pri wide", {disabled: !o.ai_pending}) : h("a", {class: "btn wide", href: "#einstellungen"}, "Sprachmodell einrichten")),
    h("h2", {}, "Gelernte Regeln"), rules.length ? list(rules.map(r => h("label", {class: "item sw"}, h("span", {class: "t"}, r.from_addr, h("span", {class: "sub"}, `${r.from_label} → ${r.to_label}, aus ${r.support} Korrekturen`)), h("input", {type: "checkbox", checked: r.enabled, onchange: act(async e => { await api("rules/" + r.id, {enabled: e.target.checked}); })})))) : note("Nach drei gleichen Korrekturen beim selben Absender entsteht eine Regel. Wichtige Inhalte bleiben trotzdem geschützt."),
    h("h2", {}, "Kategorien"), h("p", {class: "small mute"}, "Passen mehrere etwa gleich gut, gewinnt die obere."), list(S.categories.map(c => h("div", {class: "item"}, h("span", {class: "t"}, c.label, c.custom ? h("span", {class: "sub"}, "Stichworte: " + (c.keywords || "keine")) : null), c.protected ? h("span", {class: "tag good"}, "geschützt") : null, c.custom ? btn("Entfernen", async () => { await api("categories/" + encodeURIComponent(c.key), undefined, "DELETE"); render(); }) : null))),
    btn("Eigene Kategorie hinzufügen", async () => { const r = await dialog("Eigene Kategorie", null, [["label", "Name, z. B. Sportverein", ""], ["keywords", "Stichworte, durch Komma getrennt", ""], ["protected", "Vor Löschvorschlägen schützen", true]], "Hinzufügen"); if (r) { const d = await api("categories", r); toast(`${mails(d.changed)} neu eingestuft.`); render(); } }, "wide")];
}
async function senders() {
  const q = params().get("q") || "", rows = await api("senders?q=" + encodeURIComponent(q));
  const rel = (r, v) => async () => { await api("senders", {addr: r.addr, relevance: r.rel === v ? 0 : v}); render(); };
  return [head("Absender", "Auch bei unwichtigen Absendern bleiben Rechnungen, Verträge und Ähnliches geschützt.", "mehr"), h("input", {type: "search", placeholder: "Absender suchen", "aria-label": "Absender suchen", value: q, onchange: e => go("absender?q=" + encodeURIComponent(e.target.value))}),
    list(rows.map(r => h("div", {class: "item"}, h("div", {class: "t"}, h("b", {}, r.name || r.addr), h("span", {class: "sub"}, `${r.addr}. ${mails(r.n)}, ${pct(r.seen / r.n)} gelesen, meist ${r.label}`), h("div", {class: "row"}, btn("Relevant", rel(r, 1), r.rel === 1 ? "pri" : "", {ariaPressed: String(r.rel === 1)}), btn("Unwichtig", rel(r, -1), r.rel === -1 ? "pri" : "", {ariaPressed: String(r.rel === -1)}))))))];
}
const save = (k, map = x => x) => act(async e => { try { await api("settings", {[k]: map(e.target.type === "checkbox" ? e.target.checked : e.target.value)}); toast("Gespeichert."); } finally { render(); } });
const sw = (k, t, sub) => h("label", {class: "item sw"}, h("span", {class: "t"}, t, sub ? h("span", {class: "sub"}, sub) : null), h("input", {type: "checkbox", checked: S.settings[k], onchange: save(k)}));
const nf = (k, t, a, b, f = 1) => h("label", {class: "f"}, h("span", {}, t), h("input", {type: "number", inputMode: "numeric", min: a, max: b, value: Math.round(S.settings[k] * f), onchange: save(k, v => +v / f)}));
async function automation() {
  const m = S.monitor;
  return [head("Automatik", "Läuft auf deinem Cloud-Server, auch wenn das iPhone aus ist.", "mehr"),
    list(sw("monitor", "Posteingang überwachen", "Neue E-Mails erkennen und einschätzen"), sw("auto_sort", "Selbstständig einsortieren", `Klares in bestätigte Ordner, Unklares nach „${S.review_folder}“, Spam nach „${S.spam_folder}“`), sw("auto_flag", "Wichtiges mit Stern markieren"), sw("keep_important_in_inbox", "Wichtiges im Posteingang lassen")),
    h("p", {class: "small mute"}, "Die Automatik kann nicht löschen und legt nichts in den Papierkorb. Jede Verschiebung steht im Protokoll."),
    list(h("div", {class: "item"}, h("span", {class: "t"}, "Status"), h("span", {class: "r"}, m.state)), h("div", {class: "item"}, h("span", {class: "t"}, "Letzte Prüfung"), h("span", {class: "r"}, time(m.last_check))), h("div", {class: "item"}, h("span", {class: "t"}, "Verarbeitet seit Serverstart"), h("span", {class: "r"}, num(m.last_new)))), m.error ? note(m.error) : null,
    h("div", {class: "card"}, nf("auto_threshold", "Mindestsicherheit in Prozent (50 bis 95). Darunter gilt eine E-Mail als unklar.", 50, 95, 100))];
}
async function errors() {
  const l = await api("errors");
  return [head("Fehlerprotokoll", "Auch Störungen im Hintergrund erscheinen hier.", "mehr"), l.length ? [list(l.map(e => h("div", {class: "item"}, h("span", {class: "t"}, e.message, h("span", {class: "sub"}, `${time(e.ts)}, ${e.area}`))))), btn("Leeren", async () => { await api("errors", undefined, "DELETE"); render(); }, "wide")] : note("Keine Fehler.")];
}
async function settings() {
  const s = S.settings, cl = s.ai_provider === "claude", opt = (k, o) => h("select", {onchange: save(k)}, o.map(([v, t]) => h("option", {value: v, selected: s[k] === v}, t)));
  const key = h("input", {type: "password", autocomplete: "off", placeholder: S.api_key ? "ist hinterlegt" : ""});
  return [head("Einstellungen", null, "mehr"), h("h2", {}, "GMX-Konto"), S.connected && !S.auth_failed ? [note(S.email), disc()] : connectView().slice(1),
    h("h2", {}, "Sprachmodell"), h("div", {class: "card"}, h("label", {class: "f"}, h("span", {}, "Analyse durch"), h("select", {onchange: act(async e => { const v = e.target.value; try {
      if (v === "local") await api("settings", {ai_provider: v, external_consent: false});
      else if (await ask("Externe Verarbeitung erlauben?", "E-Mail-Texte werden gekürzt an Anthropic (USA) übertragen und können dort bis zu 30 Tage gespeichert werden. Kontonummern, E-Mail-Adressen, Telefonnummern und Links werden vorher entfernt, Namen und übriger Text nicht. Das kostet Guthaben auf deinem API-Konto. Ab dann gilt das auch für neue E-Mails.", "Ich stimme zu")) await api("settings", {ai_provider: v, external_consent: true}); } finally { render(); } })}, [["local", "nur eigener Server (kostenlos)"], ["claude", "zusätzlich Claude (genauer, kostenpflichtig)"]].map(([v, t]) => h("option", {value: v, selected: s.ai_provider === v}, t)))),
      cl ? [h("label", {class: "f"}, h("span", {}, "Modell"), opt("claude_model", Object.entries(S.claude_models))), h("label", {class: "f"}, h("span", {}, "Liest"), opt("ai_scope", [["uncertain", "nur unklare E-Mails (günstig)"], ["all", "alle E-Mails"]])), h("label", {class: "f"}, h("span", {}, "Anthropic-API-Schlüssel"), key), btn("Schlüssel speichern", async () => { await api("ai/key", {key: key.value}); toast(key.value ? "Verschlüsselt gespeichert." : "Schlüssel entfernt."); render(); }, "wide")] : null),
    h("h2", {}, "Löschvorschläge"), h("div", {class: "card"}, nf("ad_days", "Werbung ab Alter in Tagen", 0, 3650), nf("newsletter_days", "Newsletter ab Alter in Tagen", 0, 3650), nf("notify_days", "Automatische Nachrichten ab Alter in Tagen", 0, 3650), nf("old_days", "Alte Bestellungen, Reisen und Unklares ab Alter in Tagen", 90, 3650))];
}
const disc = () => btn("GMX-Verbindung trennen", async () => { if (await ask("Verbindung trennen?", "Die Automatik stoppt sofort und dein GMX-Passwort wird vom Server entfernt. Deine E-Mails bleiben, wo sie sind.", "Trennen", "bad")) { await api("disconnect", {forget: true}); render(); } }, "bad wide");
async function security() {
  const s = S.settings, li = (a, b, g) => h("div", {class: "item"}, h("span", {class: "t"}, a, h("span", {class: "sub"}, b)), g ? h("span", {class: "tag good"}, g) : null);
  return [head("Sicherheit", "Was die App darf und was nicht.", "mehr"),
    list(li("Endgültig löschen", "Nur du, nur aus dem Papierkorb, mit eingetipptem Bestätigungswort", "KI: nie"), li("In den Papierkorb legen", "Nur nach deiner Bestätigung", "KI: nie"), li("Verschieben", s.auto_sort && s.monitor ? "Automatisch für neue E-Mails, sonst nach Bestätigung" : "Nur nach deiner Bestätigung"), li("Unklare E-Mails", `Gelten als geschützt, kommen nach „${S.review_folder}“`), li("Erkannter Spam", `Wird in „${S.spam_folder}“ gesammelt, nie gelöscht`), li("E-Mails versenden", "Diese Funktion gibt es nicht"),
      li("Daten an Dritte", s.ai_provider === "claude" ? "Gekürzte Texte an Anthropic, von dir freigegeben" : "Keine"), li("Auf deinem Server gespeichert", "Absender, Betreff, Datum, Einordnung, Protokoll und das verschlüsselte GMX-Passwort. Keine E-Mail-Texte oder Anhänge."), li("Verbindung zu GMX", S.connected ? "Verschlüsselt über " + S.server : "Getrennt")),
    h("div", {class: "card"}, h("b", {}, "Bei GMX selbst prüfen"), h("p", {}, "GMX kann Ordner nach einer Frist selbst leeren. Stelle bei Papierkorb und Spam das Löschintervall in GMX möglichst lang oder auf „nie“. Darauf hat diese App keinen Einfluss.")),
    S.connected ? disc() : null, btn("App-Passwort ändern", async () => { const r = await dialog("App-Passwort ändern", "Alle anderen Geräte werden abgemeldet.", [["old", "Bisheriges Passwort", "", {type: "password", autocomplete: "current-password"}], ["new", "Neues Passwort, mindestens 12 Zeichen", "", {type: "password", autocomplete: "new-password"}]], "Ändern"); if (r) { await api("password", r); toast("Geändert."); } }, "wide"),
    btn("Auf allen Geräten abmelden", async () => { await api("logout", {everywhere: true}); S = null; gate(); }, "wide"),
    btn("Alle Daten auf dem Server löschen", async () => { if (await ask("Alles löschen?", "Analyse, Korrekturen, Protokoll und GMX-Zugang werden entfernt. Dein Postfach bleibt unverändert, frühere Verschiebungen lassen sich danach nicht mehr automatisch zurücknehmen.", "Löschen", "bad")) { await api("wipe", {confirm: true}); go("heute"); render(); } }, "bad wide")];
}
addEventListener("hashchange", e => S && render(e));
document.addEventListener("visibilitychange", () => { if (!document.hidden && S) tick(); });
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
gate();
