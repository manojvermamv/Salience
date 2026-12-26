"use strict";
// The page of the base. It asks the same routes as everybody else. Who may use it is told by a cookie that no script can
// read, together with a key that only pages of this very address and port can. All text is put in as text, so nothing
// that comes from outside can become a part of the page.

const $ = (id) => document.getElementById(id);
const BASE = "/v1/base";
const KEY = "salience-key"; // what the key is kept under
const PLACE_SEES = { only_me: "Only you can see it", with_link: "Whoever has the link can see it", everyone: "Everyone can see it" };
const ENDED = {
  completed: ["Done", "good"], ended_at_ceiling: ["Done", "good"], ended_empty: ["Nothing to work with", ""],
  rejected: ["Turned down", ""], stopped: ["Stopped", ""], failed: ["Did not work", "bad"],
};
const OFTEN = [["1d", "Every day"], ["2d", "Every 2 days"], ["7d", "Every week"], ["14d", "Every 2 weeks"], ["12h", "Every 12 hours"]];
const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

let home = null; // what is known now
let shownDone = 12;
let placesKnown = "";
let timer = 0;
let round = 0; // counts the refreshes, so that a late answer does not overwrite a newer one

// --- Building

function h(tag, attributes, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name === "class") element.className = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat(9).filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

let drawAnew = false; // after a stop: everything, also what somebody had begun to type

// Give a box new contents only when they are others, and never while somebody types in it.
function fill(box, key, build) {
  const text = JSON.stringify(key);
  if (!drawAnew && (box.dataset.key === text || isInUse(box))) return;
  const focus = box.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  const open = new Set([...box.querySelectorAll("details[open][data-focus]")].map((one) => one.dataset.focus));
  box.replaceChildren(...[build()].flat(9).filter(Boolean));
  box.dataset.key = text;
  for (const one of box.querySelectorAll("details[data-focus]")) one.open ||= open.has(one.dataset.focus);
  if (focus) box.querySelector(`[data-focus="${CSS.escape(focus)}"]`)?.focus();
}

// A list in which each thing has a box of its own, so that what somebody types into one keeps back no other.
function fillEach(box, items, draw, nothing) {
  const before = new Map([...box.children].map((one) => [one.dataset.of, one]));
  items.forEach((item, place) => {
    const of = item.post_id || item.approval_id || item.cycle_id || item.goal_id || item.file_sha256;
    const cell = before.get(of) || h("div", { "data-of": of });
    before.delete(of);
    if (box.children[place] !== cell) box.insertBefore(cell, box.children[place] || null);
    fill(cell, [item, item.since && since(item.since), day(home.now_at), mayDo()], () => draw(item));
  });
  for (const gone of before.values()) gone.remove();
  if (!items.length && nothing) box.append(h("p", { class: "empty" }, nothing));
}

function isInUse(box) {
  const fields = [...box.querySelectorAll("input, textarea, select")];
  return fields.some((one) => {
    if (one === document.activeElement && one.type !== "checkbox") return true;
    if (one.type === "checkbox") return one.checked !== one.defaultChecked;
    if (one.tagName === "SELECT") return one.selectedIndex !== Math.max(0, [...one.options].findIndex((o) => o.defaultSelected));
    return one.value !== one.defaultValue;
  });
}

// --- Words

const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const inside = (place) => place.replace(/^Your/, "your"); // the name of a place in the middle of a sentence

const count = (number, one, many) => `${number} ${number === 1 ? one : many}`;
const clock = (when) => when.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

function since(iso) {
  const minutes = Math.floor((new Date(home.now_at) - new Date(iso)) / 60000);
  if (minutes < 1) return "for less than a minute";
  if (minutes < 120) return `for ${count(minutes, "minute", "minutes")}`;
  if (minutes < 2880) return `for ${count(Math.floor(minutes / 60), "hour", "hours")}`;
  return `for ${Math.floor(minutes / 1440)} days`;
}

function day(iso) {
  const when = new Date(iso);
  const days = Math.round((new Date(when).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  const near = { "-1": "yesterday", 0: "today", 1: "tomorrow" }[days];
  return near || `on ${when.toLocaleDateString("en-GB", { day: "numeric", month: "long" })}`;
}
const date = (iso) => day(iso).replace(/^on /, "");
const at = (iso) => `${day(iso)} at ${clock(new Date(iso))}`;
const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

function link(address, text) {
  if (!/^https?:\/\//i.test(address || "")) return text || "";
  let host = address;
  try { host = new URL(address).hostname.replace(/^www\./, ""); } catch { /* it is shown as it is */ }
  return h("a", { href: address, target: "_blank", rel: "noopener noreferrer" }, text || host);
}

// --- Asking the API

class Refused extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function ask(method, path, body) {
  let answer, said;
  const isRead = method === "GET", key = localStorage.getItem(KEY);
  try {
    answer = await fetch(BASE + path, {
      signal: AbortSignal.timeout(isRead ? 15000 : 120000), // a post or a stop can take a while
      method, cache: "no-store", credentials: "same-origin",
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(key ? { "X-Salience-Page": key } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    said = answer.status === 204 ? null : await answer.json();
  } catch (error) {
    if (answer && error instanceof SyntaxError) said = null; // it is no JSON, and its status says enough
    else if (!isRead) throw new Refused(0, "No answer came, so it may have been done or not. Look at the page again before you repeat it.");
    else if (error.name === "TimeoutError") throw new Refused(0, "Salience has not answered for 15 seconds. Look whether it still runs on this computer. This page asks again by itself.");
    else throw new Refused(0, "Salience does not answer. Look whether it still runs on this computer. This page goes on by itself then.");
  }
  if (answer.ok) return said;
  // A late no to a request from before signing in says nothing of the key that is there now.
  if (answer.status === 401 && path !== "/session" && localStorage.getItem(KEY) === key) showGate("");
  const detail = said && said.detail;
  throw new Refused(answer.status, path === "/session" ? detail : inWords(answer.status, detail));
}

function inWords(status, detail) {
  const text = Array.isArray(detail) ? detail.map((one) => `${capital(String(one.msg))}.`).join(" ") : String(detail || "");
  if (status === 401) return "This browser is not signed in any more. Open the page again from the terminal.";
  if (status === 409 && /changed|revision/i.test(text)) return `${text} Look at it as it is now, and try again.`;
  if (status >= 500 && !text.includes(" ")) return "Something went wrong inside Salience. Try again in a minute.";
  return text || "This cannot be done now. Look at the page again, and try once more.";
}

const get = (path) => ask("GET", path);
const post = (path, body) => ask("POST", path, body === undefined ? undefined : body);

// Do what a button says. While it is done the button is off, and what goes wrong is said right there.
async function act(button, work, told) {
  const box = button.closest("[data-says]") || button.parentElement;
  let says = box.querySelector(":scope > .wrong");
  if (!says) box.append((says = h("p", { class: "wrong", role: "alert" })));
  says.textContent = "";
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    await work();
    if (told) tell(told);
    return true;
  } catch (error) {
    says.textContent = error instanceof Refused ? error.message : "Something went wrong on this page. Load it again.";
    if (!(error instanceof Refused)) console.error(error);
    return false;
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    refresh();
  }
}

let toldTimer = 0;
function tell(text) {
  $("told").textContent = text;
  clearTimeout(toldTimer);
  toldTimer = setTimeout(() => { $("told").textContent = ""; }, 6000);
}

const button = (text, work, { kind = "", told = "", focus = text, off = false } = {}) =>
  h("button", { type: "button", class: kind, "data-focus": focus, disabled: off, onclick: (event) => act(event.currentTarget, work, told) }, text);

// --- A question before what cannot be taken back

function openDialog(title, ...body) {
  const dialog = $("dialog");
  dialog.replaceChildren(h("h2", { id: "dialog-title" }, title), ...body.flat().filter(Boolean));
  if (!dialog.open) dialog.showModal();
}

const closeButton = (text) => h("button", { type: "button", onclick: () => $("dialog").close() }, text);

function askFirst(title, text, yes, work, told) {
  const go = h("button", { type: "button", class: "danger sure", onclick: async (event) => {
    if (await act(event.currentTarget, work, told)) $("dialog").close();
  } }, yes);
  const back = closeButton("No, go back");
  openDialog(title, h("p", {}, text), h("div", { "data-says": true }, h("div", { class: "row" }, go, back)));
  back.focus(); // so that a second press of Enter does nothing that cannot be undone
}

// After a stop nothing that was drawn before may stay.
const stop = async (path) => { await post(path); drawAnew = true; };

const thenAsk = (text, ...question) =>
  h("button", { type: "button", "data-focus": text, onclick: () => askFirst(...question) }, text);

function askToStopAll() {
  const go = h("button", { type: "button", class: "danger sure", onclick: (event) => act(event.currentTarget, async () => {
    const stopped = await post("/stop-everything?commands=false", { reason: "Stopped on the page" });
    drawAnew = true;
    const goesOn = stopped.work.filter((one) => one.state === "asked" || one.state === "cannot_stop");
    const out = stopped.work.filter((one) => one.state === "already_out");
    openDialog(
      goesOn.length || stopped.failures.length ? "Not everything has stopped yet" : "Everything is stopped",
      h("p", {}, `${count(stopped.cycles_stopped, "video was", "videos were")} stopped, and nothing starts by itself any more.`),
      stopped.failures.length > 0 && h("ul", {}, stopped.failures.map((one) => h("li", { class: "wrong" }, one))),
      goesOn.length > 0 && [h("h3", {}, "This still goes on:"), h("ul", {}, goesOn.map((one) => h("li", {}, one.says))),
        h("p", { class: "soft" }, "It was asked to stop, which can take some minutes. Press “Stop everything” again to have it looked at.")],
      out.length > 0 && [h("h3", {}, "This stays posted until you take it down:"), h("ul", {}, out.map((one) => h("li", {}, one.says)))],
      h("div", { class: "row" }, closeButton("Close")),
    );
  }) }, "Stop everything");
  openDialog(
    "Stop everything?",
    h("p", {}, "Every video that is being made stops, and nothing planned starts any more. What is finished stays here, and what is posted stays posted."),
    h("div", { "data-says": true }, h("div", { class: "row" }, go, closeButton("No, go back"))),
  );
  go.focus(); // this one is for a hurry, and what it stops can be made again
}

// --- The first page

const mayDo = () => home.you.is_owner;
const card = (kind, ...children) => h("article", { class: `card ${kind}`, "data-says": true }, ...children);
const toVideo = (item) => `#/video/${item.cycle_id}`;

function drawHome() {
  const { needs_you: needs, now, planned, done } = home;
  fill($("trouble"), home.trouble, () => home.trouble.map((one) => h("p", { class: "card alert" }, one)));
  document.querySelector(".needs").hidden = !needs.length;
  document.querySelector(".now").hidden = !now.length;
  document.querySelector(".start").hidden = !mayDo();
  // What waits for an answer is always there. Of what only stopped, the newest is enough at first.
  const asks = needs.filter((one) => one.kind === "request" || one.kind === "post"), stopped = needs.filter((one) => !asks.includes(one)).reverse();
  const older = stopped.slice(STOPPED_AT_FIRST);
  fillEach($("needs"), [...asks, ...stopped.slice(0, STOPPED_AT_FIRST)], needCard);
  fillEach($("needs-older"), older, needCard);
  $("older").hidden = !older.length;
  $("older").querySelector("summary").textContent = `${older.length} more that stopped`;
  fillEach($("now"), now, nowCard);
  fillEach($("planned"), planned, (one) => (one.kind === "post" ? plannedPost(one) : series(one)), "Nothing is planned.");
  fillEach($("done"), done.filter((one) => one.video_sha256), tile, "Your finished videos will be here.");
  const without = done.filter((one) => !one.video_sha256);
  document.querySelector(".ended").hidden = !without.length;
  fillEach($("ended"), without, ended);
  $("more").hidden = !home.more_done;
}

const STOPPED_AT_FIRST = 2;
const ASKS = { evidence: "Check the facts", create: "Look at the plan", publish: "Look at it before it is posted" };

function needCard(item) {
  if (item.kind === "post") return postQuestion(item);
  if (item.kind === "timetable") return series(item, "asks");
  const title = h("h3", {}, item.title);
  if (item.kind === "request") {
    return card("asks", title, h("p", {}, { evidence: "Research is done. Are these facts right?", create: "The plan is ready. Shall it be made?", publish: item.is_text ? "Shall these words be posted?" : "The video is finished. Shall it be posted?" }[item.gate]),
      h("p", { class: "soft" }, `It waits for your answer until ${date(item.ends_at)}.`),
      h("div", { class: "row" }, h("a", { class: "button main", href: `#/ask/${item.approval_id}`, "data-focus": item.approval_id }, ASKS[item.gate]), stopVideo(item)));
  }
  return card("asks", title, h("p", {}, item.says), h("div", { class: "row" },
    h("a", { class: "button main", href: toVideo(item), "data-focus": item.cycle_id }, "Look at it"), goOn(item), stopVideo(item)));
}

const goOn = (item) => mayDo() && button("Go on", () => post(`/cycles/${item.cycle_id}/resume`), { told: "It goes on.", focus: `on-${item.cycle_id}` });

function stopVideo(item) {
  return mayDo() && thenAsk("Stop", `Stop “${item.title}”?`, "It is not made any further. What is there already stays here to look at.", "Stop it",
    () => stop(`/cycles/${item.cycle_id}/end`), "It is stopped.");
}

function nowCard(item) {
  return card("", h("h3", {}, h("a", { href: toVideo(item), "data-focus": item.cycle_id }, item.title)),
    h("p", {}, h("span", { class: "busy", "aria-hidden": "true" }), item.says),
    h("p", { class: "soft" }, `Going on ${since(item.since)}.`),
    !item.is_stopping && h("div", { class: "row" }, item.preview_sha256 && h("a", { class: "button", href: toVideo(item), "data-focus": `see-${item.cycle_id}` }, "Look at the preview"), stopVideo(item)));
}

function plannedPost(item) {
  return card("", h("h3", {}, h("a", { href: toVideo(item) }, item.title)), h("p", {}, `Goes to ${inside(item.place)} ${at(item.at)}.`),
    mayDo() && h("div", { class: "row" }, thenAsk("Do not post it", "Do not post it?", `“${item.title}” is then not posted to ${inside(item.place)}. The video stays here.`, "Do not post it",
      () => post(`/posts/${item.post_id}/cancel`), "It is not posted.")));
}

function oftenOptions(chosen) {
  const known = OFTEN.some(([value]) => value === chosen) || !chosen ? OFTEN : [[chosen, `Every ${chosen.slice(0, -1)} ${chosen.endsWith("d") ? "days" : "hours"}`], ...OFTEN];
  return known.map(([value, text]) => h("option", { value, selected: value === chosen }, text));
}

function series(item, kind = "") {
  const path = `/goals/${item.goal_id}`;
  const state = item.is_stopped ? "Stopped. No video of it starts." : item.is_paused ? "Paused. No video of it starts." : item.at ? `The next one starts ${at(item.at)}.` : "";
  const form = h("form", { onsubmit: (event) => {
    event.preventDefault();
    const every = event.target.every.value, time = event.target.at.value;
    const days = every.endsWith("d") && time;
    act(event.submitter, async () => {
      await post(`${path}/timetable`, { every, ...(days ? { at: time, time_zone: ZONE } : {}) });
      event.target.reset();
      document.activeElement.blur();
    }, "The new time counts from now.");
  } },
    h("div", { class: "pair" },
      h("div", {}, h("label", { for: `every-${item.goal_id}` }, "How often?"), h("select", { id: `every-${item.goal_id}`, name: "every" }, oftenOptions(item.every))),
      h("div", {}, h("label", { for: `at-${item.goal_id}` }, "At what time?"), h("input", { id: `at-${item.goal_id}`, name: "at", type: "time", value: item.time || "" }))),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Use this time")));
  return card(kind, h("h3", {}, item.title), kind && h("p", {}, item.says),
    h("p", kind ? { class: "soft" } : {}, state), !kind && h("p", { class: "soft" }, item.says.replace(" It has no limit for a month.", "")),
    mayDo() && h("div", { class: "row" },
      item.is_stopped ? button("Start again", () => post(`${path}/start`), { told: "It starts videos again.", focus: `again-${item.goal_id}` })
        : item.is_paused ? button("Go on", () => post(`${path}/timetable/unpause`), { told: "It starts videos again.", focus: `again-${item.goal_id}` })
          : button("Pause", () => post(`${path}/timetable/pause`), { told: "It is paused.", focus: `again-${item.goal_id}` }),
      item.is_stopped ? thenAsk("Remove", `Remove “${item.title}”?`, "It is taken off this list. Its finished videos stay.", "Remove it", () => post(`${path}/timetable`, { every: null }), "It is removed.")
        : thenAsk("Stop", `Stop “${item.title}”?`, "No more videos of it start, and one that is being made now stops. Finished videos stay.", "Stop it", () => stop(`${path}/stop`), "It is stopped.")),
    mayDo() && !item.is_stopped && h("details", { "data-focus": `when-${item.goal_id}` }, h("summary", {}, "Change the time"), form));
}

function postQuestion(item) {
  const id = `there-${item.post_id}`;
  const settle = (body) => post(`/posts/${item.post_id}/settle`, { asked_about: item.sent_at, ...body });
  return card("asks", h("h3", {}, `Is “${item.title}” on ${inside(item.place)}?`), h("p", {}, item.says),
    mayDo() && h("form", { onsubmit: (event) => {
      event.preventDefault();
      act(event.submitter, () => settle({ there: true, address: event.target.address.value.trim() }), "Thank you.");
    } }, h("label", { for: id }, "It is there, at this address"), h("input", { id, name: "address", type: "url", required: true, placeholder: "The address of the post" }),
      h("div", { class: "row" }, h("button", { type: "submit", class: "main" }, "It is there"),
        thenAsk("It is not there", "Is it really not there?", "Then it is posted once more. Look there first, so that it is not there twice.", "It is not there, post it again", () => settle({ there: false }), "It is posted once more."))));
}

const fileOf = (item, sha256) => `${BASE}/videos/${item.production_id}/file?sha256=${sha256}`;

function tile(item) {
  const [state, kind] = ENDED[item.state] || [item.state, ""];
  return h("article", { class: "card tile" },
    item.picture_sha256 ? h("img", { src: fileOf(item, item.picture_sha256), alt: "", loading: "lazy" }) : h("span", { class: "blank", "aria-hidden": "true" }, "▶"),
    h("div", { class: "text" }, h("h3", {}, h("a", { href: toVideo(item), "data-focus": item.cycle_id }, item.title)),
      h("p", { class: "soft" }, h("span", { class: `tag ${kind}` }, state), ` ${capital(at(item.at))}`),
      item.posts.filter((one) => one.state === "live").map((one) => h("p", { class: "soft" }, "On ", link(one.address, inside(one.place))))));
}

function ended(item) {
  const [state, kind] = ENDED[item.state] || [item.state, ""];
  return card("", h("h3", {}, h("a", { href: toVideo(item), "data-focus": item.cycle_id }, item.title)), h("p", {}, item.says),
    h("p", { class: "soft" }, h("span", { class: `tag ${kind === "good" ? "" : kind}` }, kind === "good" ? "Ended" : state), ` ${capital(at(item.at))}`));
}

// --- The library

const KIND_NAMES = { video: "Videos", clip: "Clips", picture: "Pictures", graphic: "Graphics", music: "Music" };
let shownKind = "", shownItems = 24;

async function drawLibrary(mine) {
  const words = $("words").value.trim();
  const seen = await get(`/library?${new URLSearchParams({ words, most: shownItems, ...(shownKind ? { kind: shownKind } : {}) })}`);
  if (mine !== round) return;
  document.title = "Library · Salience";
  const all = Object.values(seen.kinds).reduce((sum, one) => sum + one, 0);
  fill($("kinds"), [shownKind, seen.kinds], () => [["", "Everything", all], ...Object.entries(KIND_NAMES).map(([kind, name]) => [kind, name, seen.kinds[kind] || 0])]
    .filter(([kind, , number]) => number || !kind || kind === shownKind)
    .map(([kind, name, number]) => h("button", { type: "button", class: "chip", "aria-pressed": String(kind === shownKind), "data-focus": `kind-${kind}`,
      onclick: () => { shownKind = kind; shownItems = 24; refresh(); } }, `${name} ${number}`)));
  if ($("found").textContent !== seen.says) $("found").textContent = seen.says;
  fillEach($("items"), seen.items, libraryTile);
  $("more-items").hidden = !seen.more || shownItems >= 500;
}

const usedIn = (item) => item.used_in.filter((video) => video.cycle_id).map((video) => h("a", { href: `#/video/${video.cycle_id}` }, video.title));

function libraryTile(item) {
  const from = item.start_seconds + Math.min(0.5, (item.seconds || 1) / 2); // the very first picture is often black
  const uses = usedIn(item);
  return h("article", { class: "card tile" },
    item.kind === "music" ? h("span", { class: "blank", "aria-hidden": "true" }, "♪")
      : h("video", { muted: true, playsinline: true, preload: "metadata", tabindex: "-1", "aria-hidden": "true", src: `${fileOf(item, item.file_sha256)}#t=${from}` }),
    h("div", { class: "text" },
      h("h3", {}, h("button", { type: "button", class: "plain", "data-focus": item.file_sha256, onclick: () => openItem(item) }, item.title)),
      h("p", { class: "soft" }, h("span", { class: "tag" }, KIND_NAMES[item.kind].replace(/s$/, "")), item.seconds ? ` ${count(Math.max(1, Math.round(item.seconds)), "second", "seconds")}` : ""),
      h("p", { class: "soft" }, item.whose, item.rights && [" ", link(item.rights.page_url, "Source")]),
      item.kind !== "video" && h("p", { class: "soft" }, uses.length ? ["In ", uses[0], uses.length > 1 && ` and ${count(uses.length - 1, "other", "others")}`] : "In no finished video.")));
}

function openItem(item) {
  const src = `${fileOf(item, item.file_sha256)}#t=${item.start_seconds}`, uses = usedIn(item);
  const plays = item.kind === "music" ? h("audio", { controls: true, src }) : h("video", { controls: true, playsinline: true, src });
  openDialog(item.title, plays,
    h("p", {}, item.whose),
    item.rights && h("p", {}, "Source: ", link(item.rights.page_url), item.rights.licence_url && [". Licence: ", link(item.rights.licence_url)], "."),
    uses.length ? [h("h3", {}, item.kind === "video" ? "Everything about it" : "Used in"), h("ul", {}, uses.map((one) => h("li", {}, one)))] : h("p", { class: "soft" }, "It is in no finished video."),
    h("div", { class: "row" }, closeButton("Close")));
}

let findTimer = 0;
$("words").addEventListener("input", () => { clearTimeout(findTimer); findTimer = setTimeout(() => { shownItems = 24; refresh(); }, 250); });
$("find").addEventListener("submit", (event) => { event.preventDefault(); refresh(); });
$("more-items").addEventListener("click", () => { shownItems = Math.min(500, shownItems + 24); refresh(); });
// A film that nobody looks at any more does not go on speaking, and a link in the dialog leads away from it.
$("dialog").addEventListener("close", () => $("dialog").replaceChildren());
$("dialog").addEventListener("click", (event) => { if (event.target.closest('a[href^="#"]')) $("dialog").close(); });

// --- Starting a video

const form = $("start");

async function drawChoices() {
  const places = mayDo() ? (await get("/places")).filter((place) => place.works) : [];
  const known = JSON.stringify(places.map((place) => [place.place_id, place.name]));
  if (known === placesKnown) return;
  placesKnown = known;
  const chosen = $("then").value;
  $("then").replaceChildren(
    h("option", { value: "" }, "Show it to me here"),
    h("option", { value: "ask" }, "Ask me at each step"),
    ...places.flatMap((place) => [
      h("option", { value: `post:${place.place_id}` }, `Ask me, then post it to ${inside(place.name)}`),
      h("option", { value: `each:${place.place_id}` }, `Ask me at each step, then post it to ${inside(place.name)}`),
    ]),
  );
  if ([...$("then").options].some((one) => one.value === chosen)) $("then").value = chosen;
}

function drawForm() {
  $("post-at-row").hidden = !$("then").value.includes(":");
  form.querySelector("button[type=submit]").textContent = $("regular").open ? "Plan these videos" : "Make this video";
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const then = $("then").value, isRegular = $("regular").open, isPosted = then.includes(":");
  const order = { about: $("about").value, seconds: Number($("seconds").value), ask_first: then === "ask" || then.startsWith("each:") };
  if (isPosted) order.post_to = then.slice(5);
  if (isPosted && $("post-at").value) Object.assign(order, { post_at: $("post-at").value, time_zone: ZONE });
  if (isRegular) order.every = $("every").value;
  if (isRegular && order.every.endsWith("d") && $("at").value) Object.assign(order, { at: $("at").value, time_zone: ZONE });
  act(event.submitter || form.querySelector("button[type=submit]"), async () => {
    await post("/videos", order);
    $("about").value = "";
    $("regular").open = false;
    drawForm();
  }, isRegular ? "It is planned." : "It has begun. On this Mac 30 seconds of video take about 7 minutes, with a first look after about 3. You can close this page.");
});
form.addEventListener("change", drawForm);
$("regular").addEventListener("toggle", drawForm);
$("every").append(...oftenOptions("1d"));

// --- One video

const box = (parent, name) => {
  let found = parent.querySelector(`:scope > [data-box="${name}"]`);
  if (!found) parent.append((found = h("section", { "data-box": name })));
  return found;
};
const section = (title, ...children) => [h("h2", {}, title), ...children];
const back = () => h("a", { href: "#/", "data-focus": "back" }, "← All videos");

function player(item, sha256, picture, captions) {
  return h("video", { controls: true, playsinline: true, preload: "metadata", src: fileOf(item, sha256), poster: picture ? fileOf(item, picture) : undefined },
    captions && h("track", { kind: "captions", label: "Captions", srclang: "en", src: `${BASE}/videos/${item.production_id}/captions?sha256=${sha256}` }));
}

/** The very pictures that are posted, each with its words for whoever cannot see it. They are moved from side to side. */
const slideList = (item, slides) => h("ol", { class: "slides", tabindex: "0", role: "list", "aria-label": `${slides.length} slides` },
  slides.map((one) => h("li", {}, h("img", { src: fileOf(item, one.sha256), alt: one.says, width: 1080, height: 1350 }))));

async function drawVideo(cycleId, mine) {
  const cycle = await get(`/cycles/${cycleId}?commands=false`);
  const productionId = cycle.outputs.production_id;
  const video = productionId ? await get(`/videos/${productionId}?commands=false`) : null;
  if (mine !== round) return;
  latest = video;
  const all = [...home.needs_you, ...home.now, ...home.planned, ...home.done];
  const item = all.find((one) => one.cycle_id === cycleId) || { cycle_id: cycleId };
  const title = (video && (video.headline || video.topic)) || item.title || "A video";
  const about = { ...item, cycle_id: cycleId, title, production_id: productionId };
  const isOpen = ["running", "waiting", "held"].includes(cycle.state);
  const says = item.says || (cycle.timeline.at(-1) || {}).summary;
  const one = $("one"), file = video && video.file, posts = video ? video.posts : item.posts || [];

  fill(box(one, "head"), [title], () => [back(), h("h1", { tabindex: "-1" }, title)]);
  document.title = `${title} · Salience`;
  fill(box(one, "state"), [cycle.state, says, isOpen && since(item.since || cycle.timeline[0].at), cycle.pending_approval_id, mayDo()], () => {
    if (cycle.state === "waiting" && cycle.pending_approval_id) {
      return card("asks", h("p", {}, says), h("div", { class: "row" }, h("a", { class: "button main", href: `#/ask/${cycle.pending_approval_id}` }, "Look and answer"), stopVideo(about)));
    }
    if (cycle.state === "held") return card("asks", h("p", {}, says), h("div", { class: "row" }, goOn(about), stopVideo(about)));
    if (isOpen) {
      return card("", h("p", {}, h("span", { class: "busy", "aria-hidden": "true" }), says),
        h("p", { class: "soft" }, `Going on ${since(item.since || cycle.timeline[0].at)}.`), h("div", { class: "row" }, stopVideo(about)));
    }
    return file && file.is_ready ? [] : card("", h("p", {}, says));
  });

  fill(box(one, "words"), [cycle.words, posts, mayDo()], () => cycle.words ? [cycle.words.slides && slideList(about, cycle.words.slides), cycle.words.parts.map((part) => card("", h("p", { class: "post" }, part))), whereItIs(posts)] : []);
  fill(box(one, "file"), [file && [file.file_sha256, file.is_ready, file.is_current, file.why_not, file.notes, file.credits], posts, mayDo()], () => file ? drawFile(about, video, file, posts) : []);
  const preview = isOpen && video && !(file && file.is_current) && video.preview_sha256;
  fill(box(one, "preview"), [preview], () => preview ? section("Preview, not checked yet",
    h("div", { class: "watch" }, player(about, preview), h("p", {}, "This is how far the video is. It is small, nobody has checked it, and a drawing stands for each shot that is not there yet. What is not good can be changed below already."))) : []);
  fill(box(one, "clips"), [video && video.may_be_taken], () => video && video.may_be_taken.length ? section("Only you can judge these",
    h("p", { class: "soft" }, "Nobody could tell whether something in these clips would hurt or shock people. Look at them before you use one."),
    h("ol", { class: "numbered" }, video.may_be_taken.map((clip) => h("li", {}, h("span", { class: "number" }, clip.shot),
      card("shot", h("div", {}, h("p", {}, link(clip.page_url, clip.title)), h("p", { class: "soft" }, clip.why),
        mayDo() && h("div", { class: "row" }, button("Use this clip", () => change({ kind: "choose_take", take_id: clip.take_id }), { told: "It is used.", focus: clip.take_id }))),
      clip.file_sha256 && piece(about, clip)))))) : []);
  drawParts(box(one, "lines"), video && video.text ? "Its lines" : "What is said", video, about, video ? video.lines : [], lineCard);
  drawParts(box(one, "shots"), "What is seen", video, about, video ? video.shots : [], shotCard);
  fill(box(one, "facts"), video && video.facts, () => video && video.facts.length ? section("The facts it rests on", factList(video.facts)) : []);
  fill(box(one, "happened"), [cycle.timeline.length, day(home.now_at)], () => h("details", { "data-focus": "happened" }, h("summary", {}, "What has happened so far"),
    h("ol", { class: "happened card" }, cycle.timeline.filter((line) => line.summary).reverse().map((line) => h("li", {}, h("time", { datetime: line.at }, `${capital(day(line.at))} ${clock(new Date(line.at))}`), h("span", {}, line.summary))))));
}

const whereItIs = (posts) => posts.filter((one) => one.state === "live").map((one) => h("div", { class: "card", "data-says": true }, h("p", {}, "It is on ", link(one.address, inside(one.place)), "."),
      mayDo() && h("div", { class: "row" }, thenAsk("Take it down", `Take it down from ${inside(one.place)}?`, "Nobody can see it there any more. What was made stays here.", "Take it down", () => post(`/posts/${one.post_id}/take-down`), "It is being taken down."))));

function drawFile(about, video, file, posts) {
  const unsure = [...new Set([...file.notes, ...(file.why_not ? [file.why_not] : [])])];
  const isWide = video.settings.aspect === "16:9";
  const accept = h("form", { "data-says": true, onsubmit: (event) => {
    event.preventDefault();
    act(event.submitter, () => change({ kind: "accept_video", file_sha256: file.file_sha256, reason: event.target.reason.value.trim() }), "You took it as it is.");
  } }, h("label", { for: "accept" }, "Why is it good as it is?"), h("textarea", { id: "accept", name: "reason", rows: 2, maxlength: 300, required: true }),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Take it as it is")));
  return h("div", { class: `watch ${isWide ? "wide" : ""}` }, player(about, file.file_sha256, file.picture_sha256, file.has_captions), h("div", { class: "list" },
    h("p", {}, !file.is_current ? h("span", { class: "tag" }, "You changed the video since. A new one is made.")
      : file.is_ready ? h("span", { class: "tag good" }, "Ready") : h("span", { class: "tag bad" }, "Not ready"), ` ${Math.round(file.seconds)} seconds, made ${at(file.made_at)}`),
    unsure.length > 0 && h("div", { class: "card" }, h("h3", {}, "What is not certain"), h("ul", { class: "facts" }, unsure.map((one) => h("li", {}, one)))),
    whereItIs(posts),
    mayDo() && !file.is_ready && file.is_current && h("details", { "data-focus": "accept" }, h("summary", {}, "I looked at it, and it is good as it is"), accept),
    h("div", { class: "row" }, h("a", { class: "button", download: `${about.title.replace(/[^\p{L}\p{N} -]/gu, "").trim() || "video"}.mp4`, href: fileOf(about, file.file_sha256) }, "Save the video")),
    file.credits.length > 0 && h("div", { class: "card" }, h("h3", {}, "Credits"), h("ul", { class: "facts soft" }, file.credits.map((one) => h("li", {}, one))))));
}

// The base refuses a change of a video that is not as it was seen. What was seen here is what the last refresh showed.
let latest = null;
const change = (one) => post(`/videos/${latest.production_id}/changes`, { expected_revision: latest.revision, changes: [one] });

// While somebody types, their box stays as it was. If its part became another one meanwhile, they are told before theirs is used.
function changePart(kind, id, seen, one) {
  const now = latest[kind].find((part) => part[id] === seen.part[id]);
  const reads = (part) => (part ? part.text || part.what : "");
  if (reads(now) === reads(seen.part)) return change(one);
  seen.part = now || seen.part;
  throw new Refused(0, now ? `This was changed meanwhile. It is now “${reads(now)}”. Press once more to use yours.` : "This part is not in the video any more. Load the page again.");
}

// Each line and shot is a box of its own, so that what somebody types into one stays while the others change.
function drawParts(where, title, video, about, parts, draw) {
  if (!parts.length) { if (drawAnew || !isInUse(where)) { where.replaceChildren(); delete where.dataset.count; } return; }
  if (where.dataset.count !== String(parts.length)) {
    if (!drawAnew && isInUse(where)) return;
    where.replaceChildren(...section(title, h("ol", { class: "numbered" }, parts.map((part) => h("li", {}, h("span", { class: "number", "aria-hidden": "true" }, part.number), h("div", {}))))));
    where.dataset.count = parts.length;
  }
  parts.forEach((part, at) => {
    const cell = where.querySelector("ol").children[at].lastElementChild;
    fill(cell, [part, video.doing, mayDo()], () => draw(part, video, about));
  });
}

function wish(id, label, value, most, text, send, hint) {
  return h("form", { "data-says": true, onsubmit: (event) => {
    event.preventDefault();
    const field = event.target.wish;
    act(event.submitter, async () => { await send(field.value.trim()); field.value = field.defaultValue; field.blur(); }, "It is changed, and that part is made again.");
  } }, h("label", { for: id }, label), h("textarea", { id, name: "wish", rows: 2, maxlength: most, required: Boolean(value) }, value),
    hint && h("p", { class: "soft" }, hint), h("div", { class: "row" }, h("button", { type: "submit" }, text)));
}

function lineCard(line, video) {
  const seen = { part: line };
  const said = line.objection;
  return card(said ? "asks" : "", h("p", {}, line.text),
    said && [h("p", { class: "wrong" }, line.against), mayDo() && h("div", { class: "row" }, button("I answer for these words",
      () => change({ kind: "confirm_words", line_id: line.line_id, text: line.text, objection: said }), { told: "You answer for these words.", focus: `words-${line.line_id}` }))],
    mayDo() && h("details", { "data-focus": `line-${line.line_id}` }, h("summary", {}, "Change this line"),
      wish(`line-${line.line_id}`, "What should be said instead?", line.text, 600, "Use these words", (text) => changePart("lines", "line_id", seen, { kind: "set_line", line_id: line.line_id, text }),
        "Say only what the facts below say. Otherwise you are asked whether you answer for it.")));
}

function piece(about, take) {
  const from = take.start_seconds || 0, until = take.seconds ? `,${from + take.seconds}` : "";
  return h("video", { controls: true, muted: true, playsinline: true, preload: "metadata", src: `${fileOf(about, take.file_sha256)}#t=${from}${until}`, "aria-label": "The clip of this shot" });
}

function shotCard(shot, video, about) {
  const seen = { part: shot };
  const take = shot.takes.find((one) => one.counts && one.file_sha256);
  const source = take && take.source;
  return card("shot", h("div", { class: "list" }, h("p", {}, shot.what),
    source ? h("p", { class: "soft" }, "From ", link(source.page_url, source.title), source.author ? `, by ${source.author}` : "") : h("p", { class: "soft" }, take ? `Made by ${take.tool}.` : "Not made yet."),
    mayDo() && h("details", { "data-focus": `shot-${shot.shot_id}` }, h("summary", {}, "Change this shot"),
      wish(`shot-${shot.shot_id}`, "What should be seen?", shot.what, 400, "Show this instead", (text) => changePart("shots", "shot_id", seen, { kind: "set_shot", shot_id: shot.shot_id, wanted: text })),
      wish(`again-${shot.shot_id}`, "Or the same once more. What should be different?", "", 400, "Make it again", (text) => changePart("shots", "shot_id", seen, { kind: "redo_shot", shot_id: shot.shot_id, note: text })))),
  take && piece(about, take));
}

const factList = (facts) => h("ul", { class: "facts card" }, facts.map((fact) => h("li", {}, h("p", {}, fact.text),
  h("p", { class: "soft" }, fact.says, " ", fact.address && link(fact.address), fact.lines && ` Said in line ${fact.lines.join(" and ")}.`),
  fact.may_be_said === false && h("p", { class: "wrong" }, "This may not be said any more. Change its line."))));

// --- One question

async function drawAsk(approvalId, mine) {
  const asked = await get(`/approvals/${approvalId}?commands=false`);
  if (mine !== round) return;
  const one = $("one");
  const item = [...home.needs_you, ...home.done, ...home.now].find((each) => each.cycle_id === asked.cycle_id) || {};
  const subject = asked.subject, isOpen = asked.status === "pending";
  const about = { ...item, production_id: subject.production_id || item.production_id };
  document.title = "Your answer · Salience";
  // What is asked about never changes. Only whether it is still open does, and what an agent says of it.
  fill(box(one, "head"), [approvalId, item.title], () => [back(), h("h1", { tabindex: "-1" }, { evidence: "Are these facts right?", create: "Shall this video be made?", publish: "Shall this be posted?" }[asked.gate]), h("p", { class: "soft" }, item.title)]);
  fill(box(one, "open"), [isOpen, asked.status], () => isOpen ? [] : h("div", { class: "card" }, h("p", {}, {
    approved: "This was answered with yes.", rejected: "This was answered with no.", expired: "The time for this answer is over. Go back and press “Go on” to be asked again.",
    cancelled: "This question does not count any more, because something changed. Go back to see what is asked now." }[asked.status]),
  asked.reason && isAnswered(asked) && h("p", { class: "soft" }, asked.reason)));
  fill(box(one, "advice"), asked.advice, () => asked.advice.map((said) => h("div", { class: "card" }, h("p", {}, h("strong", {}, `${said.by.replace(/^ai:/, "The agent “")}” advises ${said.action === "approve" ? "yes" : "no"}: `), said.reason),
    h("p", { class: "soft" }, "This is only advice. You decide."))));
  const what = box(one, "what");
  if (what.dataset.of !== approvalId) {
    what.dataset.of = approvalId;
    what.replaceChildren(...[subject.claims ? askFacts(subject) : subject.posts ? askPosts(about, subject) : subject.lines ? askPlan(subject) : askOther(asked)].flat(9).filter(Boolean));
  }
  fill(box(one, "answer"), [approvalId, isOpen], () => isOpen ? answerForm(asked) : []);
}

const isAnswered = (asked) => asked.status === "approved" || asked.status === "rejected";

function askFacts(subject) {
  const disputed = subject.disputed || [];
  return [h("p", {}, "It says only what is ticked here. Take the tick away from what is wrong; it is then never used again."),
    h("div", { class: "card facts" }, subject.claims.map((claim) => h("label", { class: "claim" }, h("input", { type: "checkbox", checked: true, value: claim.claim_id, name: "keep" }),
      h("span", {}, claim.text, h("br"), h("span", { class: "soft" }, claim.sources_say || count(claim.supporting, "source says this.", "sources say this."), " ", claim.address && link(claim.address)))))),
    disputed.length > 0 && section("Left out, because sources disagree", h("ul", { class: "facts card" }, disputed.map((claim) => h("li", {}, h("p", {}, claim.text), h("p", { class: "soft" }, `${claim.said_by} says this. `, claim.contradicted_by.map((other) => [`${other.publisher} says: “${other.words}” `, link(other.address), " "]))))))];
}

const money = (micros) => (micros ? `$${(micros / 1e6).toFixed(2)}` : "nothing");

function askPlan(subject) {
  return [h("p", { class: "card" }, h("strong", {}, subject.most_micros ? `It costs ${money(subject.price_micros)}, and at most ${money(subject.most_micros)}.` : "It costs nothing."), ` ${subject.seconds} seconds, ${count(subject.shots.length, "shot", "shots")}.`),
    subject.headline && h("h2", {}, `“${subject.headline}”`),
    section("What is said", h("ol", { class: "numbered" }, subject.lines.map((line, at) => h("li", {}, h("span", { class: "number" }, at + 1), h("div", { class: "card" }, h("p", {}, line.text), partSoft(line)))))),
    section("What is seen", h("ol", { class: "numbered" }, subject.shots.map((shot, at) => h("li", {}, h("span", { class: "number" }, at + 1), h("div", { class: "card" }, h("p", {}, shot.what), partSoft(shot, `${Math.round(shot.seconds)} seconds. ${shot.how.join(" ")} `)))))),
    h("details", {}, h("summary", {}, "How it looks and sounds"), h("ul", { class: "card" }, subject.how.map((one) => h("li", {}, one)))),
    notes([...subject.notes, ...subject.not_told.map((one) => `Not told: “${one.text}” ${one.why}`)])];
}

const partSoft = (part, first = "") => h("p", { class: "soft" }, first, part.is_made ? "It is there already." : `Made with ${part.tool || "no tool"}${part.price_micros ? ` for ${money(part.price_micros)}` : ""}.`,
  part.may_step_in.length > 0 && ` If that fails: ${part.may_step_in.map((one) => `${one.tool}${one.price_micros ? ` for ${money(one.price_micros)}` : ""}`).join(", ")}.`, part.differs.length > 0 && ` ${part.differs.join(" ")}`);

function askPosts(about, subject) {
  const agent = (subject.written_by || "").startsWith("ai:") && subject.written_by.slice(3);
  return h("div", { class: "watch" }, subject.video_sha256 && player(about, subject.video_sha256, subject.picture_sha256, Boolean(subject.captions_sha256)), subject.slides && slideList(about, subject.slides), h("div", { class: "list" },
    agent && h("p", { class: "card" }, h("strong", {}, `An agent (${agent}) wrote this.`)),
    subject.posts.map((one) => h("article", { class: "card" }, h("h2", {}, `On ${inside(one.name)}`), one.title && h("h3", {}, one.title),
      one.parts ? h("ol", { class: "numbered" }, one.parts.map((part, at) => h("li", {}, h("span", { class: "number" }, at + 1), h("p", { class: "post" }, part)))) : h("p", { class: "post" }, one.text),
      h("p", { class: "soft" }, `${one.outside ? `Posted as ${one.account}. ${PLACE_SEES[one.who_can_see]}.` : "Only people on this computer can see it."} ${one.send_at}`),
      one.outside && h("p", {}, h("strong", {}, "It leaves this computer.")))),
    subject.already_there.length > 0 && h("div", { class: "card" }, h("h3", {}, "It is there already"), subject.already_there.map((one) => h("p", {}, one))),
    subject.facts && section("The facts it rests on", h("ul", { class: "facts card" }, subject.facts.map((fact) => h("li", {}, h("p", {}, fact.text), h("p", { class: "soft" }, fact.said_by && `${fact.said_by} says this. `, fact.address && link(fact.address)))))),
    notes(subject.notes)));
}

const askOther = (asked) => h("div", { class: "card" }, h("p", {}, asked.summary), h("p", {}, asked.subject.cycle_limit_micros ? `It may cost up to ${money(asked.subject.cycle_limit_micros)}.` : "It costs nothing."));
const notes = (all) => all.length > 0 && h("div", { class: "card" }, h("h3", {}, "What you should know"), h("ul", { class: "facts" }, all.map((one) => h("li", {}, one))));

function answerForm(asked) {
  const YES = { evidence: "Yes, use these facts", create: "Yes, make it", publish: "Yes, post it" };
  const answer = (event, action) => {
    const reason = $("reason").value.trim();
    const dropped = [...document.querySelectorAll("input[name=keep]:not(:checked)")].map((one) => one.value);
    const all = document.querySelectorAll("input[name=keep]").length;
    act(event.currentTarget, async () => {
      if (action === "approve" && all && dropped.length === all) throw new Refused(0, "Leave at least one fact ticked, or press “No”.");
      if (action === "reject" && !reason) { $("reason").focus(); throw new Refused(0, "Say in a few words why not. It is kept, so that you can look it up later."); }
      await post(`/approvals/${asked.approval_id}/decision`, {
        action, reason: reason || "Looked at it on the page.", subject_sha256: asked.subject_sha256,
        ...(asked.gate === "evidence" && dropped.length ? { rejected_claim_ids: dropped } : {}),
      });
      location.hash = "#/";
    }, action === "approve" ? "Yes. It goes on." : "No. It goes no further.");
  };
  return h("div", { class: "card answer", "data-says": true }, h("label", { for: "reason" }, "Why? ", h("span", { class: "soft" }, "(needed only for a no)")), h("input", { id: "reason", type: "text", maxlength: 500, autocomplete: "off" }),
    h("div", { class: "row" }, h("button", { type: "button", class: "main", onclick: (event) => answer(event, "approve") }, YES[asked.gate]), h("button", { type: "button", onclick: (event) => answer(event, "reject") }, "No, stop it here")));
}

// --- Going on

let where = null;

function showGate(says) {
  home = null;
  localStorage.removeItem(KEY);
  $("gate").hidden = false;
  $("home").hidden = $("one").hidden = $("library").hidden = $("stop-all").hidden = document.querySelector("nav").hidden = true;
  $("items").replaceChildren();
  $("says").textContent = "";
  $("gate-says").textContent = says;
}

async function draw() {
  const mine = ++round;
  const seen = await get(`/home?done=${shownDone}`);
  if (mine !== round) return;
  home = seen;
  $("gate").hidden = true;
  $("away").hidden = true;
  $("stop-all").hidden = !mayDo();
  $("says").textContent = mayDo() ? home.says : `${home.says} You are here as ${home.you.name}.`;
  const [, kind, id] = location.hash.split("/");
  const isOne = (kind === "video" || kind === "ask") && ID.test(id || "");
  const isLibrary = kind === "library";
  if (where !== location.hash) {
    $("one").replaceChildren();
    if (where !== null) window.scrollTo(0, 0);
  }
  $("home").hidden = isOne || isLibrary;
  $("one").hidden = !isOne;
  $("library").hidden = !isLibrary;
  document.querySelector("nav").hidden = false;
  for (const one of document.querySelectorAll("nav a")) one.toggleAttribute("aria-current", !isOne && one.hash === (isLibrary ? "#/library" : "#/"));
  if (isOne) {
    await (kind === "video" ? drawVideo(id, mine) : drawAsk(id, mine));
    if (mine === round && where !== location.hash && where !== null) $("one").querySelector("h1")?.focus();
  } else if (isLibrary) {
    await drawLibrary(mine);
    if (mine === round && where !== location.hash && where !== null) $("library").querySelector("h1").focus();
  } else {
    document.title = home.needs_you.length ? `(${home.needs_you.length}) Salience` : "Salience";
    drawHome();
    if (where === null || !$("then").options.length) await drawChoices();
  }
  if (mine === round) { where = location.hash; drawAnew = false; }
}

async function refresh() {
  clearTimeout(timer);
  if (!localStorage.getItem(KEY)) return; // not signed in yet, or just being signed in
  // Whoever is signed in can stop everything, also while nothing else can be shown.
  if (!home) $("stop-all").hidden = !localStorage.getItem(KEY);
  try {
    await draw();
  } catch (error) {
    if (!(error instanceof Refused)) throw error;
    if (error.status === 404) location.hash = "#/";
    else if (error.status !== 401) { $("away").textContent = error.message; $("away").hidden = false; }
  } finally {
    clearTimeout(timer);
    if (!document.hidden && $("gate").hidden) timer = setTimeout(refresh, home && home.now.length ? 4000 : 10000);
  }
}

$("stop-all").addEventListener("click", askToStopAll);
$("more").addEventListener("click", () => { shownDone = Math.min(200, shownDone + 24); refresh(); });
$("leave").addEventListener("click", async () => { await ask("DELETE", "/session").catch(() => null); showGate("You are signed out."); });
window.addEventListener("hashchange", () => signIn() || refresh());
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("gate").hidden) refresh(); });

// The code works once, and is taken out of the address before anything else is done.
function signIn() {
  if (!location.hash.startsWith("#code=")) return false;
  const code = location.hash.slice(6);
  history.replaceState(null, "", "/");
  // A code that is used up does no harm in a browser that is signed in already.
  ask("POST", "/session", { code })
    .then((opened) => localStorage.setItem(KEY, opened.key))
    .catch((error) => { if (!localStorage.getItem(KEY)) { showGate(error.message); throw error; } })
    .then(refresh, () => {});
  return true;
}

drawForm();
signIn() || (localStorage.getItem(KEY) ? refresh() : showGate(""));
