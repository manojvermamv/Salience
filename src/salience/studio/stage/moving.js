// Lettering that moves: captions in which the word that is spoken now is lit, and headlines that come and leave. It
// stands on titles.js, so it looks as the lettering that stands still. A picture depends on its number alone.
"use strict";

const LIT = [255, 214, 10];
const OUTLINE = 0.13; // of the size of the letters, half of it outside of them
const TURNS = 3; // pictures in which a word is lit, and in which a caption comes where there was none
// Captions of a few large words. From varg's `active-word-pop` (vargHQ/skills, MIT): letters of 88 pixels, a word that
// comes at 112% and settles at 106%, and is lit one or two pictures before it is said.
const EARLY = 2; // pictures
const LARGER = 0.06;
const AT_FIRST = 0.06; // more than that, while it comes
const SETTLES = 4; // pictures until it has settled
const APART = 0.17; // of the size of the letters: no further than this a word grows to either side, or it would touch the next
const within = (x) => Math.min(1, Math.max(0, x));
const slowing = (x) => 1 - Math.pow(1 - within(x), 3);
/** The same, a little too far and back. */
const springing = (x) => 1 + 2.4 * Math.pow(within(x) - 1, 3) + 1.4 * Math.pow(within(x) - 1, 2);

let told = null; // the order
let shown = []; // each text of it, as it stands
let paper, pen, under, dark, ground, soft, alone, one; // four papers, each with its pen
let grounded = null; // the caption whose outline and shadow are on the ground, since they stay while its words are lit

function sheet(width, height) {
  const canvas = document.createElement("canvas");
  [canvas.width, canvas.height] = [width, height];
  // Drawn by the processor from the first picture on. Else the browser would change over after some of them.
  return [canvas, canvas.getContext("2d", { willReadFrequently: true })];
}

/** Set every text up. What is given back is the lines of each, or null for one that nobody could read. */
function arrange(order) {
  told = order;
  [paper, pen] = sheet(order.width, order.height);
  [under, dark] = sheet(order.width, order.height);
  [ground, soft] = sheet(order.width, order.height);
  [alone, one] = sheet(order.width, order.height);
  grounded = null;
  shown = order.texts.map(settled);
  return shown.map((one) => one && one.spots.map(({ line }) => line));
}

/** The usual look of what is told. */
const usual = () => (told.look === "pop" ? "pop" : told.role);

function settled(text) {
  const stands = text.place ? put(text) : standing(pen, { ...told, role: usual(), text: text.text });
  if (!stands) return null;
  pen.font = stands.font;
  let from = 0; // how many letters stand in the lines before
  const owners = text.words.flatMap((word, number) => Array(word.text.replace(/\s/g, "").length).fill(number));
  const runs = stands.spots.flatMap((spot, line) => {
    const found = runsOf(spot, owners, from).map((run) => ({ ...run, line }));
    from += spot.line.replace(/\s/g, "").length;
    return found;
  });
  const [above, below] = inked(stands);
  const middle = { x: stands.middle, y: (above + below) / 2 };
  const starts = text.words.map(({ start_ms }) => Math.round((start_ms * told.fps) / 1000));
  // A word grows around its own middle. A letter that others touch would lie over them, so it stays as it is.
  for (const run of runs) {
    const wide = pen.measureText(run.text).width;
    run.most = run.isAlone ? Math.min(1, (2 * APART * stands.size) / wide / (LARGER + AT_FIRST)) : 0;
    run.middle = { x: run.x + wide / 2, y: run.y - stands.size * 0.35 };
  }
  return { ...stands, runs, middle, starts, first: text.first, end: text.end };
}

/** From which line of the picture to which something of a text is drawn. */
function inked({ size, spots }) {
  const [first, last] = [spots[0], spots.at(-1)];
  const edge = (size * OUTLINE) / 2;
  return [first.y - reach(pen, first.line).above - edge, last.y + reach(pen, last.line).below + edge];
}

/** A text in the place that it was given, as large as told or as fits there. */
function put({ text, place }) {
  for (let share = place.size; ; share *= 0.95) {
    const stands = standing(pen, { ...told, role: usual(), text }, share);
    if (!stands) return null;
    const [above, below] = inked(stands);
    const room = place.bottom - place.top;
    if (below - above > room * 1.06) continue;
    // Captions one after the other keep one base line, whichever letters they have.
    const high = Math.max(stands.size * 0.78, reach(pen, stands.spots[0].line).above) + (stands.size * OUTLINE) / 2;
    const top = told.role === "caption" ? place.top + high : place.top + (room - below + above) / 2 + stands.spots[0].y - above;
    const down = top - stands.spots[0].y;
    return { ...stands, spots: stands.spots.map((spot) => ({ ...spot, y: spot.y + down })) };
  }
}

const BACKWARDS = /[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}]/u;

/** What of a line is lit or moves by itself, with where it begins: the words, or letters where words have no spaces.
 * Words that run against the line, such as a name in Latin letters in an Arabic one, stay together. */
function runsOf({ line, x, y }, owners, from) {
  const runs = [];
  let at = from;
  for (let spot = 0; spot < line.length; spot++) {
    if (/\s/.test(line[spot])) continue;
    const owner = owners.length ? owners[at] : null;
    const last = runs.at(-1);
    if (last && last.end === spot && last.owners.at(-1) === owner) last.end = spot + 1;
    else runs.push({ start: spot, end: spot + 1, owners: [owner] });
    at += 1;
  }
  const isBackwards = BACKWARDS.test(line.match(/\p{L}/u)?.[0] ?? "");
  const against = ({ start, end }) => {
    const text = line.slice(start, end);
    return isBackwards ? !BACKWARDS.test(text) : BACKWARDS.test(text);
  };
  const together = [];
  for (const run of runs) {
    const last = together.at(-1);
    if (last && against(last) && against(run)) {
      last.end = run.end;
      last.owners.push(...run.owners);
    } else together.push(run);
  }
  const wide = pen.measureText(line).width;
  return together.map(({ start, end, owners: said }) => {
    const before = pen.measureText(line.slice(0, isBackwards ? end : start)).width;
    const isAlone = !/\S/.test((line[start - 1] ?? "") + (line[end] ?? ""));
    return { text: line.slice(start, end), owners: said, isAlone, x: isBackwards ? x + wide - before : x + before, y };
  });
}

// --- What is seen in a picture

/** Which text is there, and for each of its runs how it stands: see `how`. */
function stateOf(number) {
  const at = shown.findIndex(({ first, end }) => first <= number && number < end);
  if (at < 0) return null;
  return told.role === "caption" ? captionAt(at, number) : headlineAt(at, number);
}

function captionAt(at, number) {
  const { first, end, runs, starts } = shown[at];
  // One caption after the other changes at once. Only after a pause does it come softly.
  const comes = shown[at - 1]?.end === first ? 1 : within((number - first + 1) / (TURNS + 1));
  const goes = shown[at + 1]?.first === end ? 1 : within((end - number) / (TURNS + 1));
  const isPop = told.look === "pop";
  const passed = (word) => number - starts[word] + (isPop ? EARLY : 0);
  const since = (word) => (word < starts.length ? within((passed(word) + 1) / TURNS) : 0);
  const lit = (word) => (starts.length ? since(word) * (1 - since(word + 1)) : 0);
  const solid = Math.min(comes, goes);
  const larger = (word) => LARGER + AT_FIRST * (1 - within((passed(word) + 1 - TURNS) / SETTLES));
  return {
    at,
    runs: runs.map(({ owners, most }) => {
      const shines = Math.max(...owners.map(lit));
      if (!isPop || !shines) return { solid, lit: shines };
      return { solid, lit: shines, scale: 1 + most * shines * larger(owners.find((word) => lit(word) === shines)) };
    }),
  };
}

function headlineAt(at, number) {
  const { first, end, runs, size } = shown[at];
  const lasts = end - first;
  const coming = Math.max(1, Math.round(Math.min(0.6 * told.fps, 0.35 * lasts)));
  const going = Math.max(1, Math.round(Math.min(0.35 * told.fps, 0.25 * lasts)));
  const [come, go] = [within((number - first + 1) / coming), slowing((end - number) / going)];
  const lines = shown[at].spots.length;
  // Each a little after the one before it.
  const turn = (number, count, spread) => slowing(come * (1 + spread) - (count > 1 ? (spread * number) / (count - 1) : 0));
  const moves = {
    rise: (_, place) => {
      const here = turn(place, runs.length, 0.8);
      return { solid: here * go, down: size * (0.6 * (1 - here) - 0.35 * (1 - go)) };
    },
    slide: ({ line }) => {
      const here = turn(line, lines, 0.4);
      return { solid: here * go, aside: size * 1.3 * (1 - go - (1 - here)) };
    },
    grow: () => ({ solid: slowing(come * 2) * go, scale: 0.8 + 0.2 * springing(come) + 0.08 * (1 - go) }),
  }[told.look];
  return { at, runs: runs.map(moves) };
}

/** The numbers of the pictures that differ from the one before, and of the last one. */
function changes() {
  const found = [];
  let before = null;
  for (let number = 0; number < told.frames; number++) {
    const now = JSON.stringify(stateOf(number));
    if (now !== before || number === told.frames - 1) found.push(number);
    before = now;
  }
  return found;
}

// --- Drawing

/** One picture, as the letters of a PNG file. */
async function pictureOf(number) {
  const state = stateOf(number);
  pen.reset();
  if (state) drawn(shown[state.at], state);
  const file = await new Promise((done) => paper.toBlob(done, "image/png"));
  return await new Promise((done) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.readAsDataURL(file);
  });
}

/** The runs of a text. Those that are as solid as each other are drawn as one and then laid on the paper, so that a text
 * that fades shows no outline through its letters. */
function drawn(text, state) {
  const { runs } = text;
  for (const solid of new Set(state.runs.map((run) => run.solid))) {
    if (solid <= 0) continue;
    const some = runs.map((run, number) => ({ ...run, ...how(state.runs[number]) })).filter((run) => run.solid === solid);
    // The outline and its shadow stay while the words of a caption are lit, unless one of them grows.
    if (told.look !== "lit" || grounded !== state.at) outline(text, some);
    grounded = state.at;
    one.reset();
    one.drawImage(ground, 0, 0);
    one.font = text.font;
    each(one, text, some, (run) => {
      one.fillStyle = `rgb(${LIT.map((part) => Math.round(255 + (part - 255) * run.lit)).join(",")})`;
      one.fillText(run.text, run.x, run.y);
    });
    pen.globalAlpha = solid;
    pen.drawImage(alone, 0, 0);
  }
}

/** How a run stands: how solid and how much lit it is, how far from its place, and how large. */
const how = (run) => ({ lit: 0, aside: 0, down: 0, scale: 1, ...run });

/** The outline on paper of its own, so that all of it has one shadow and no word darkens the one beside it. */
function outline(text, some) {
  dark.reset();
  [dark.font, dark.lineJoin, dark.lineWidth] = [text.font, "round", text.size * OUTLINE];
  dark.fillStyle = dark.strokeStyle = "rgb(13,13,13)";
  each(dark, text, some, (run) => {
    dark.strokeText(run.text, run.x, run.y);
    dark.fillText(run.text, run.x, run.y);
  });
  soft.reset();
  [soft.shadowColor, soft.shadowBlur, soft.globalAlpha] = ["rgba(0,0,0,0.75)", text.size * 0.24, 0.9];
  soft.drawImage(under, 0, 0);
}

function each(on, text, some, draw) {
  for (const run of some) {
    const { scale, aside, down } = run;
    const { middle } = told.role === "caption" ? run : text;
    on.setTransform(scale, 0, 0, scale, middle.x * (1 - scale) + aside, middle.y * (1 - scale) + down);
    draw(run);
  }
}
