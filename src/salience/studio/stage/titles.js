// Lettering: one text on a see-through picture, as large as its role wants and its place allows. The breaks that were
// asked for are kept when each line fits; else it is broken into as few lines as it needs, of about the same length.
"use strict";

/** Shares of the picture's shorter side and of the safe area's height. `place` is 0 at its bottom and 1 at its top. */
const ROLES = {
  caption: { size: 0.056, tallest: 0.45, weight: 900, place: 0 },
  pop: { size: 0.0815, tallest: 0.45, weight: 900, place: 0 }, // 88 pixels of 1080: a few words at a time, see moving.js
  headline: { size: 0.085, tallest: 0.75, weight: 900, place: 0.6 },
  credit: { size: 0.03, tallest: 0.6, weight: 600, place: 1 }, // it can stand there while captions are shown
};
const SMALLEST = 7; // pixels; under this nobody can read it
const UNSPACED = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/u;

/** What a text can be broken into, each piece with what stands before it in a line. `whole` ones must fit in one. */
function pieces(text) {
  const found = [];
  for (const word of text.split(" ")) {
    const isUnspaced = UNSPACED.test(word);
    if (!isUnspaced && [...word].length <= 30) {
      found.push({ text: word, before: " ", whole: true });
      continue;
    }
    // Rather smaller letters than a broken word, except for a web address or a script that puts no spaces.
    const cut = new Intl.Segmenter(undefined, { granularity: isUnspaced ? "word" : "grapheme" });
    let before = " ";
    for (const { segment } of cut.segment(word)) {
      if (before === "" && /^\p{P}+$/u.test(segment)) found.at(-1).text += segment; // none begins a line
      else found.push({ text: segment, before, whole: false });
      before = "";
    }
  }
  return found;
}

function broken(pen, all, width) {
  const lines = [""];
  for (const { text, before } of all) {
    const longer = lines.at(-1) ? lines.at(-1) + before + text : text;
    if (lines.at(-1) && reach(pen, longer).wide > width) lines.push(text);
    else lines[lines.length - 1] = longer;
  }
  return lines;
}

/** How far a line reaches, by its advance or by what is drawn, whichever is more. */
function reach(pen, line) {
  const seen = pen.measureText(line);
  const left = Math.max(0, seen.actualBoundingBoxLeft);
  const right = Math.max(seen.width, seen.actualBoundingBoxRight);
  return { left, wide: left + right, above: seen.actualBoundingBoxAscent, below: seen.actualBoundingBoxDescent };
}

/** How far apart lines stand. Marks piled up on a letter get the room that they take. */
function spacing(pen, lines, size) {
  const all = lines.map((line) => reach(pen, line));
  const above = Math.max(size * 0.9, ...all.map((one) => one.above));
  const below = Math.max(size * 0.25, ...all.map((one) => one.below));
  return { below, line: Math.max(size * 1.2, above + below) };
}

function laid(pen, text, size, room) {
  const fits = (lines) =>
    lines.every((line) => reach(pen, line).wide <= room.width) &&
    lines.length * spacing(pen, lines, size).line <= room.height;
  const asked = text.split("\n");
  if (fits(asked)) return asked;
  const all = pieces(text.replaceAll("\n", " "));
  if (all.some((one) => one.whole && reach(pen, one.text).wide > room.width)) return null;
  const fewest = broken(pen, all, room.width);
  if (!fits(fewest)) return null;
  let [narrow, wide] = [room.width / 4, room.width];
  while (wide - narrow > size / 8) {
    const middle = (narrow + wide) / 2;
    const lines = broken(pen, all, middle);
    if (lines.length === fewest.length && lines.every((line) => reach(pen, line).wide <= middle)) wide = middle;
    else narrow = middle;
  }
  return broken(pen, all, wide);
}

/** A text as it stands in its role's usual place: its size and font, and each line with where it begins, on its base
 * line. Null when it would be too small to read. A `share` makes it smaller than usual. */
function standing(pen, { text, role, width, height, safe }, share = 1) {
  const style = ROLES[role];
  const area = safe.bottom - safe.top;
  // Captions stand low, beside the buttons of an app. All else ends above these, where there is more room.
  const [right, floor] = style.place ? [safe.right, Math.min(safe.low, safe.bottom)] : [safe.low_right, safe.bottom];
  let size = style.size * Math.min(width, height) * share;
  let lines = null;
  for (; size >= SMALLEST; size *= 0.95) {
    pen.font = `${style.weight} ${size}px "Avenir Next", system-ui, "Noto Sans", "DejaVu Sans", Arial, sans-serif`;
    // The outline and its softness need room around the letters.
    const room = { width: right - safe.left - size / 2, height: Math.min(area * style.tallest, floor - safe.top) - size / 2 };
    if ((lines = laid(pen, text, size, room))) break;
  }
  if (!lines) return null;
  const { below, line: apart } = spacing(pen, lines, size);
  const left = area - size / 2 - lines.length * apart;
  const bottom = Math.min(safe.bottom - size / 4 - style.place * left, floor - size / 4) - below;
  const middle = (safe.left + right) / 2;
  const spots = lines.map((line, number) => {
    const { left: over, wide } = reach(pen, line);
    return { line, x: middle - wide / 2 + over, y: bottom - (lines.length - 1 - number) * apart };
  });
  return { size, font: pen.font, spots, middle };
}

/** The letters of a PNG file, and the lines on it; null when the text would be too small to read. */
async function lettered(order) {
  const { width, height } = order;
  const paper = document.createElement("canvas");
  [paper.width, paper.height] = [width, height];
  const pen = paper.getContext("2d");
  const stands = standing(pen, order);
  if (!stands) return null;
  const { size, spots } = stands;
  const each = (draw) => spots.forEach(({ line, x, y }) => draw(line, x, y));
  // The outline on paper of its own, so that all of it has one shadow and no line darkens the one above it.
  const under = document.createElement("canvas");
  [under.width, under.height] = [width, height];
  const dark = under.getContext("2d");
  [dark.font, dark.lineJoin, dark.lineWidth] = [pen.font, "round", size * 0.13];
  dark.fillStyle = dark.strokeStyle = "rgb(13,13,13)";
  each((line, x, y) => {
    dark.strokeText(line, x, y);
    dark.fillText(line, x, y);
  });
  [pen.shadowColor, pen.shadowBlur, pen.globalAlpha] = ["rgba(0,0,0,0.75)", size * 0.24, 0.9];
  pen.drawImage(under, 0, 0);
  [pen.shadowColor, pen.globalAlpha, pen.fillStyle] = ["transparent", 1, "white"];
  each((line, x, y) => pen.fillText(line, x, y));
  const file = paper.toDataURL("image/png");
  return { lines: spots.map(({ line }) => line), file: file.slice(file.indexOf(",") + 1) };
}
