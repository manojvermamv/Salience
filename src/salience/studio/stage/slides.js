// Slides: one still picture for each, with its words as large as there is room for. Nothing is ever cut. What does not fit
// is drawn over the edge and said so by its place, so that whoever asked can refuse it.
"use strict";

const FACE = 'system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif'; // as on every other graphic
const LOOKS = {
  hook: { weight: 800, apart: 1.12, ink: "white" },
  figure: { weight: 800, apart: 1.05, ink: "number" },
  text: { weight: 600, apart: 1.27, ink: "white" },
  source: { weight: 400, apart: 1.3, ink: "light" },
  heading: { weight: 800, apart: 1.2, ink: "white" },
  entry: { weight: 400, apart: 1.3, ink: "white" },
};
const GAPS = { hook: 0, figure: 44, text: 52, source: 26, heading: 0, entry: 22 }; // above a text that is not the first
const FOOT = 70; // what the number of the slide takes at the bottom, with the room above it

/** A colour as the Mac's graphic names it: hue, saturation and brightness. */
function tint(hue, saturation, brightness) {
  const channel = (shift) => {
    const at = (shift + hue * 6) % 6;
    return Math.round(255 * brightness * (1 - saturation * Math.max(0, Math.min(at, 4 - at, 1))));
  };
  return `rgb(${channel(5)},${channel(3)},${channel(1)})`;
}

/** A text in lines of at most this width. Only an address may be broken within, and only behind one of its signs. */
function inLines(pen, text, width, isEntry) {
  const lines = [""];
  for (const word of text.split(" ")) {
    const pieces = isEntry && pen.measureText(word).width > width / 2 ? word.split(/(?<=[/.?=&_-])/) : [word];
    pieces.forEach((piece, at) => {
      const last = lines.at(-1);
      const longer = last && at === 0 ? `${last} ${piece}` : last + piece;
      if (last && pen.measureText(longer).width > width) lines.push(piece);
      else lines[lines.length - 1] = longer;
    });
  }
  return lines;
}

/** Every text at one share of the way from its smallest to its largest letters, below each other from 0. */
function stacked(pen, texts, sizes, share, width) {
  let y = 0;
  const all = texts.map(({ role, text }, at) => {
    const { weight, apart } = LOOKS[role];
    const { smallest, largest } = sizes[role];
    const size = smallest + (largest - smallest) * share;
    const font = `${weight} ${size}px ${FACE}`;
    pen.font = font;
    const lines = inLines(pen, text, width, role === "entry");
    const wide = Math.max(...lines.map((line) => pen.measureText(line).width));
    if (at) y += GAPS[role];
    const top = y;
    y += lines.length * size * apart;
    return { role, text, size, font, lines, wide, top, bottom: y, step: size * apart };
  });
  return { all, high: y, wide: Math.max(...all.map((one) => one.wide)) };
}

/** One slide as the letters of a JPEG file, and where each of its texts stands. */
function slide({ kind, texts, number, count, width, height, margin, sizes, hue }) {
  const paper = document.createElement("canvas");
  [paper.width, paper.height] = [width, height];
  const pen = paper.getContext("2d");
  pen.fontKerning = "normal";

  const under = pen.createLinearGradient(0, height, width * 0.4, 0);
  under.addColorStop(0, tint(hue, 0.62, 0.2));
  under.addColorStop(1, tint(hue - 0.05, 0.55, 0.36));
  pen.fillStyle = under;
  pen.fillRect(0, 0, width, height);

  const room = { width: width - 2 * margin, height: height - 2 * margin - FOOT };
  let made = null;
  for (let share = 1; ; share -= 0.05) {
    made = stacked(pen, texts, sizes, Math.max(0, share), room.width);
    if ((made.wide <= room.width && made.high <= room.height) || share <= 0) break;
  }
  // The sources are a list and begin at the top. Everything else stands in the middle, a little above it.
  const begins = margin + (kind === "sources" ? 0 : Math.max(0, (room.height - made.high) * 0.45));
  const inks = { white: "white", number: tint(hue - 0.04, 0.45, 1), light: tint(hue - 0.04, 0.22, 0.95) };
  pen.textBaseline = "alphabetic";
  const letters = made.all.map((one) => {
    pen.font = one.font;
    pen.fillStyle = inks[LOOKS[one.role].ink];
    one.lines.forEach((line, at) => {
      // The letters stand in the middle of their line: about 0.35 of their size reaches from there to its base.
      pen.fillText(line, margin, begins + one.top + (at + 0.5) * one.step + one.size * 0.35);
    });
    return {
      role: one.role,
      text: one.lines.join(" "),
      size: one.size,
      left: margin,
      top: begins + one.top,
      right: margin + one.wide,
      bottom: begins + one.bottom,
    };
  });

  // Which one this is, so that the list on the last slide can name it.
  const foot = height - margin;
  pen.fillStyle = tint(hue - 0.04, 0.45, 0.9);
  pen.fillRect(margin, foot - 8, 72, 8);
  pen.font = `600 30px ${FACE}`;
  pen.fillStyle = inks.light;
  pen.textAlign = "right";
  pen.fillText(`${number}/${count}`, width - margin, foot);
  const file = paper.toDataURL("image/jpeg", 0.92);
  return { letters, file: file.slice(file.indexOf(",") + 1) };
}
