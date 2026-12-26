// The stage that every scene stands on: the same background, label, words and source as the other graphics have, and a
// camera whose middle is the free place beside the words. A picture depends on its number alone: there is no clock and no
// chance in it, so the same order gives the same pictures.
"use strict";

const PI = Math.PI;
const clamp = (x, low = 0, high = 1) => Math.min(high, Math.max(low, x));
const eased = (x) => 1 - Math.pow(1 - clamp(x), 3);
const mixed = (a, b, share) => a + (b - a) * share;

/** Numbers between 0 and 1 that look like chance and are the same each time. */
function chance(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let one = Math.imul(state ^ (state >>> 15), 1 | state);
    one = (one + Math.imul(one ^ (one >>> 7), 61 | one)) ^ one;
    return ((one ^ (one >>> 14)) >>> 0) / 4294967296;
  };
}

/** A colour as the Mac's graphic names it: hue, saturation and brightness. */
function colour(hue, saturation, brightness) {
  const channel = (shift) => {
    const at = (shift + hue * 6) % 6;
    return brightness * (1 - saturation * Math.max(0, Math.min(at, 4 - at, 1)));
  };
  return [channel(5), channel(3), channel(1)];
}
const css = (rgb, alpha = 1) => `rgba(${rgb.map((one) => Math.round(one * 255)).join(",")},${alpha})`;
const three = (rgb) => new THREE.Color().setRGB(rgb[0], rgb[1], rgb[2], THREE.SRGBColorSpace);

class Stage {
  constructor(order) {
    this.order = order;
    const { width, height, hue } = order;
    [this.width, this.height, this.unit] = [width, height, Math.min(width, height)];
    this.written = []; // every text that is seen, for whoever checks it
    this.tints = {
      number: colour(hue - 0.04, 0.45, 1),
      light: colour(hue - 0.04, 0.3, 0.95),
      main: colour(hue - 0.05, 0.62, 0.78),
      deep: colour(hue, 0.62, 0.42),
    };
    this.canvas = document.createElement("canvas");
    [this.canvas.width, this.canvas.height] = [width, height];
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(1);
    this.renderer.setSize(width, height, false);
    this.renderer.autoClear = false;
    this.renderer.debug.onShaderError = (gl, program, vertex, fragment) => {
      throw new Error(`${gl.getShaderInfoLog(vertex)} ${gl.getShaderInfoLog(fragment)}`);
    };
    this.flat = new THREE.Scene(); // lettering, in pixels from the top left
    this.flatCamera = new THREE.OrthographicCamera(0, width, 0, height, -10, 10);
    this.world = new THREE.Scene();
    this.parts = []; // what is lettered, with the moment at which it comes
    this.quiet = []; // where lettering is, by its left, top, right and bottom
    this.setBackground(hue);
    this.setWords();
    this.setLights();
  }

  // --- What the other graphics have too

  setBackground(hue) {
    const uniforms = {
      size: { value: new THREE.Vector2(this.width, this.height) },
      share: { value: 0 },
      deep: { value: colour(hue, 0.62, 0.2) },
      light: { value: colour(hue - 0.05, 0.55, 0.38) },
      near: { value: colour(hue - 0.1, 0.5, 0.75) },
      far: { value: colour(hue, 0.5, 0.5) },
    };
    this.background = new THREE.Mesh(
      new THREE.PlaneGeometry(2, 2),
      new THREE.ShaderMaterial({
        uniforms,
        depthTest: false,
        depthWrite: false,
        vertexShader: "void main() { gl_Position = vec4(position.xy, 0.0, 1.0); }",
        fragmentShader: `
          uniform vec2 size; uniform float share; uniform vec3 deep, light, near, far;
          vec3 glow(vec3 under, vec2 middle) {
            float away = clamp(distance(gl_FragCoord.xy, middle * size) / (size.x * 0.75), 0.0, 1.0);
            return mix(under, mix(near, far, away), 0.35 * (1.0 - away));
          }
          void main() {
            vec2 way = vec2(size.x * 0.4, size.y);
            vec3 seen = mix(deep, light, clamp(dot(gl_FragCoord.xy, way) / dot(way, way), 0.0, 1.0));
            seen = glow(seen, vec2(0.15 + 0.22 * share, 0.8 + 0.08 * share));
            seen = glow(seen, vec2(0.9 - 0.22 * share, 0.25 - 0.08 * share));
            // A grain finer than one step of colour, without which so soft a change shows as stripes.
            float grain = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
            gl_FragColor = vec4(seen + (grain - 0.5) / 255.0, 1.0);
          }`,
      }),
    );
    this.background.frustumCulled = false;
    this.back = new THREE.Scene();
    this.back.add(this.background);
  }

  /** The label, the whole words and their source, and `free`: the place beside them for the scene itself. */
  setWords() {
    const { order, unit, width } = this;
    // From the line `low` on, the buttons of an app leave less room: up to `low_right`.
    const { top, bottom, left: edge, right, low, low_right } = order.safe;
    const isWide = width / this.height > 1.3 && !order.plain; // where the scene stands beside the words
    const spare = unit * 0.02;
    const left = edge + spare;
    let across = isWide ? width * 0.42 - left : right - spare - left;
    this.letter(order.label, {
      size: unit * 0.026,
      bold: true,
      alpha: 0.75,
      spaced: true,
      left,
      top: top + unit * 0.012,
      at: 0,
    });
    const from = top + unit * 0.075;
    // Without a scene the words take its place, down to where the captions stand.
    let most = order.plain ? bottom - (bottom - top) * 0.22 - from - unit * 0.15 : (bottom - top) * (isWide ? 0.6 : 0.3);
    const style = { size: unit * (order.plain ? 0.075 : isWide ? 0.062 : 0.056), bold: true, numbers: true };
    if (low < bottom) {
      // They end above the buttons with their source, or stand beside them in shorter lines, whichever leaves them larger.
      const above = Math.min(most, low - from - unit * 0.17);
      const narrow = low_right - spare - left;
      const size = (wide, high) => this.fitted(order.words.text, { ...style, width: wide, tallest: high }).size;
      if (order.plain && size(narrow, most) > size(across, above)) across = narrow;
      else most = above;
    }
    const words = this.letter(order.words.text, { ...style, left, top: from, width: across, tallest: most, at: 0.1 });
    let end = words.top + words.high;
    if (order.words.source) {
      const line = new THREE.Mesh(
        new THREE.PlaneGeometry(1, 1),
        new THREE.MeshBasicMaterial({ color: 0xffffff, depthTest: false, side: THREE.DoubleSide }),
      );
      this.flat.add(line);
      const high = Math.round(unit * 0.007),
        above = Math.round(end + unit * 0.032);
      this.rule = (moment) => {
        const wide = Math.max(1, unit * 0.14 * eased((moment - 0.4) / 0.6));
        line.visible = moment > 0.4;
        line.scale.set(wide, high, 1);
        line.position.set(left + wide / 2, above + high / 2, 0);
      };
      const source = this.letter(order.words.source, {
        size: unit * 0.034,
        alpha: 0.85,
        left,
        top: above + high + unit * 0.016,
        width: across,
        tallest: unit * 0.09,
        at: 0.4,
      });
      end = source.top + source.high;
    }
    const begins = isWide ? width * 0.47 : edge;
    const above = isWide ? top + unit * 0.02 : end + unit * 0.035;
    // Lettering keeps to `free`. In a tall picture the forms may reach further down, where an app lays its own words.
    const deep = this.height / width > 1.6 ? bottom + this.height * 0.09 : bottom;
    this.free = { left: begins, top: above, width: low_right - begins, height: bottom - above, deep: deep - above };
  }

  // --- Lettering

  /** How a text is set when it is as large as it fits, but no larger than `size`: with which pen, and in which lines. */
  fitted(text, { size, bold = false, spaced = false, width = Infinity, tallest = Infinity }) {
    const pen = document.createElement("canvas").getContext("2d");
    let lines, high;
    for (; ; size *= 0.95) {
      pen.font = `${bold ? 700 : 400} ${size}px system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif`;
      pen.letterSpacing = `${spaced ? size * 0.18 : -size * 0.008}px`;
      lines = wrapped(pen, text, width);
      high = Math.ceil(lines.length * size * 1.27);
      const widest = Math.max(...lines.map((line) => pen.measureText(line).width));
      if ((widest <= width && high <= tallest) || size < 12) return { pen, lines, high, size };
    }
  }

  /** One text on paper of its own. */
  write(text, style) {
    const { alpha = 1, numbers = false, tint = [1, 1, 1], centred = false } = style;
    const { pen, lines, high, size } = this.fitted(text, style);
    const wide = Math.ceil(Math.max(...lines.map((line) => pen.measureText(line).width)));
    const edge = Math.ceil(size * 0.3);
    const { font, letterSpacing } = pen;
    [pen.canvas.width, pen.canvas.height] = [wide + 2 * edge, high + 2 * edge];
    [pen.font, pen.letterSpacing, pen.textBaseline] = [font, letterSpacing, "alphabetic"];
    lines.forEach((line, number) => {
      let across = edge + (centred ? (wide - pen.measureText(line).width) / 2 : 0);
      const down = edge + size * (0.98 + number * 1.27);
      for (const piece of numbers ? line.split(/([$€£]?\d[\d.,]*\d%?|[$€£]?\d%?)/) : [line]) {
        pen.fillStyle = css(numbers && /\d/.test(piece) ? this.tints.number : tint, alpha);
        pen.fillText(piece, across, down);
        across += pen.measureText(piece).width;
      }
    });
    this.written.push(text);
    return { paper: pen.canvas, wide, high, size, lines: lines.length };
  }

  /** One text as a sheet that can be moved. With `at` it stands at `left` and `top` and comes at that moment. */
  letter(text, { left = 0, top = 0, at = null, ...style }) {
    const { paper, wide, high, size, lines } = this.write(text, style);
    const sheet = this.sheet(paper);
    const placed = { wide, high, size, lines, left, top };
    const spot = new THREE.Vector4();
    this.quiet.push(spot);
    placed.put = (x, y, shown = 1, scale = 1) => {
      sheet.material.uniforms.shown.value = shown;
      sheet.visible = shown > 0.002;
      sheet.scale.set(paper.width * scale, paper.height * scale, 1);
      // On whole pixels where it stands still, so that it is as sharp as it was drawn.
      sheet.position.set(x + (wide / 2) * scale, y + (high / 2) * scale, 0);
      spot.set(x, y, x + wide * scale, y + high * scale);
    };
    if (at !== null) this.parts.push({ placed, at });
    return placed;
  }

  sheet(paper) {
    const sheet = new THREE.Mesh(new THREE.PlaneGeometry(1, 1).scale(1, -1, 1), this.ink(this.printed(paper)));
    this.flat.add(sheet); // there down is down, as on paper
    return sheet;
  }

  printed(paper) {
    const map = new THREE.CanvasTexture(paper);
    [map.colorSpace, map.premultiplyAlpha, map.anisotropy] = [THREE.NoColorSpace, true, 8];
    return map;
  }

  ink(map) {
    return new THREE.ShaderMaterial({
      uniforms: { map: { value: map }, shown: { value: 1 }, side: { value: 0 }, tone: { value: [0, 0, 0] } },
      vertexShader:
        "varying vec2 spot; void main() { spot = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: `uniform sampler2D map; uniform float shown, side; uniform vec3 tone; varying vec2 spot;
        void main() { vec4 ink = texture2D(map, spot); gl_FragColor = vec4(mix(ink.rgb, tone * ink.a, side), ink.a) * shown; }`,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      side: THREE.DoubleSide,
      blending: THREE.CustomBlending,
      blendSrc: THREE.OneFactor,
      blendDst: THREE.OneMinusSrcAlphaFactor,
      blendSrcAlpha: THREE.OneFactor,
      blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
    });
  }

  // --- The world

  setLights() {
    // Soft boxes of light that the forms mirror. Nothing of this is seen itself.
    const room = new THREE.Scene();
    room.background = three(this.tints.deep).multiplyScalar(0.35);
    const box = (x, y, z, wide, high, strength) => {
      const one = new THREE.Mesh(
        new THREE.PlaneGeometry(wide, high),
        new THREE.MeshBasicMaterial({
          color: new THREE.Color(strength, strength, strength * 1.05),
          side: THREE.DoubleSide,
        }),
      );
      one.position.set(x, y, z);
      one.lookAt(0, 0, 0);
      room.add(one);
    };
    box(-6, 6, 5, 6, 4, 7);
    box(7, 2, 3, 2, 8, 4);
    box(0, 9, -2, 9, 5, 3);
    box(-7, -2, -4, 3, 6, 1.5);
    const maker = new THREE.PMREMGenerator(this.renderer);
    this.world.environment = maker.fromScene(room, 0.03).texture;
    this.world.environmentIntensity = 0.9;
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(-4, 7, 8);
    this.world.add(sun);
  }

  /** Look at the world so that a stretch of `units` fills `share` of the free place, and 0, 0, 0 is at its middle. */
  look({ units, middle = 0.5, lens = 24, from = [0, 0, 1], high = this.free.height }) {
    const { free, width, height } = this;
    const pixels = Math.min(free.width / units[0], high / units[1]);
    const away = height / (2 * Math.tan((lens * PI) / 360) * pixels);
    this.camera = new THREE.PerspectiveCamera(lens, width / height, away / 20, away * 6);
    this.centre = { x: free.left + free.width / 2, y: free.top + high * middle };
    this.camera.setViewOffset(width, height, width / 2 - this.centre.x, height / 2 - this.centre.y, width, height);
    this.camera.position
      .set(...from)
      .normalize()
      .multiplyScalar(away);
    this.camera.lookAt(0, 0, 0);
    this.camera.updateMatrixWorld();
    this.pixels = pixels;
  }

  /** Where a point of the world is seen, in pixels from the top left. */
  seen(point) {
    const at = point.clone().project(this.camera);
    return { x: ((at.x + 1) / 2) * this.width, y: ((1 - at.y) / 2) * this.height, depth: at.z };
  }

  /** Something that shines and fades out where it would come near a text, so that no line or dot ever stands between two
   * figures. `spot` is where the text is, as in `quiet`. */
  shine(rgb, spot) {
    return new THREE.ShaderMaterial({
      uniforms: {
        ink: { value: rgb },
        shown: { value: 0 },
        spot: { value: spot },
        edge: { value: this.unit * 0.035 },
        high: { value: this.height },
      },
      vertexShader:
        "varying vec3 out_; void main() { out_ = normalMatrix * normal; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: `uniform vec3 ink; uniform float shown, edge, high; uniform vec4 spot; varying vec3 out_;
        void main() { vec2 at = vec2(gl_FragCoord.x, high - gl_FragCoord.y);
          vec2 gap = max(spot.xy - at, at - spot.zw);
          float off = smoothstep(0.0, edge, length(max(gap, 0.0)));
          gl_FragColor = vec4(ink * (0.62 + 0.38 * clamp(dot(normalize(out_), normalize(vec3(-0.4, 0.7, 0.6))), 0.0, 1.0)), shown * off); }`,
      transparent: true,
    });
  }

  /** The point of the world that is seen at a place of the picture, so much nearer or further than the middle. */
  placed(x, y, near) {
    const way = new THREE.Vector3((x / this.width) * 2 - 1, 1 - (y / this.height) * 2, 0.5).unproject(this.camera);
    const eye = this.camera.position;
    way.sub(eye).normalize();
    const ahead = eye.clone().negate().normalize();
    return eye.clone().addScaledVector(way, (eye.length() - near) / way.dot(ahead));
  }

  stuff(rgb, more = {}) {
    return new THREE.MeshStandardMaterial({ color: three(rgb), roughness: 0.32, metalness: 0.25, ...more });
  }

  /** Dust in the light, which gives the picture depth. It keeps away from all lettering, where a dot could be read as
   * a point between two figures. */
  dust(count, spread) {
    const next = chance(this.order.seed);
    const spots = new Float32Array(count * 3).map(() => (next() - 0.5) * 2 * spread);
    const shape = new THREE.BufferGeometry();
    shape.setAttribute("position", new THREE.BufferAttribute(spots, 3));
    const material = new THREE.ShaderMaterial({
      uniforms: {
        ink: { value: this.tints.light },
        large: { value: this.unit * 0.0095 },
        shown: { value: 0 },
        away: { value: this.camera.position.length() },
        size: { value: [this.width, this.height] },
        quiet: { value: this.quiet },
        edge: { value: this.unit * 0.05 },
      },
      vertexShader: `uniform float large, away, edge; uniform vec2 size; uniform vec4 quiet[${this.quiet.length}];
        varying float near, off;
        void main() { vec4 at = modelViewMatrix * vec4(position, 1.0); near = away / -at.z;
          gl_PointSize = large * near * (1.0 + fract(position.x * 7.0)); gl_Position = projectionMatrix * at;
          vec2 spot = (vec2(gl_Position.x, -gl_Position.y) / gl_Position.w * 0.5 + 0.5) * size;
          off = 1.0;
          for (int one = 0; one < ${this.quiet.length}; one++) {
            vec2 gap = max(quiet[one].xy - spot, spot - quiet[one].zw);
            off *= smoothstep(0.3 * edge, edge, max(gap.x, gap.y));
          } }`,
      fragmentShader: `uniform vec3 ink; uniform float shown; varying float near, off;
        void main() { float round = 1.0 - smoothstep(0.0, 0.5, distance(gl_PointCoord, vec2(0.5)));
          gl_FragColor = vec4(ink, off * round * shown * clamp(near - 0.6, 0.04, 0.32)); }`,
      transparent: true,
      depthWrite: false,
    });
    const points = new THREE.Points(shape, material);
    points.frustumCulled = false;
    this.world.add(points);
    return (moment, seconds) => {
      material.uniforms.shown.value = eased(moment / 1.2);
      points.rotation.y = 0.12 * (moment / seconds) - 0.06;
      points.position.y = (spread * 0.04 * moment) / seconds;
    };
  }

  /** A soft shadow on the ground, or a soft light with another colour. */
  spot(rgb, strength, size, blending = THREE.NormalBlending) {
    const material = new THREE.ShaderMaterial({
      uniforms: { ink: { value: rgb }, strength: { value: strength } },
      vertexShader:
        "varying vec2 at; void main() { at = uv * 2.0 - 1.0; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: `uniform vec3 ink; uniform float strength; varying vec2 at;
        void main() { float near = clamp(1.0 - length(at), 0.0, 1.0); gl_FragColor = vec4(ink, strength * near * near * (3.0 - 2.0 * near)); }`,
      transparent: true,
      depthWrite: false,
      blending,
      side: THREE.DoubleSide,
    });
    const one = new THREE.Mesh(new THREE.PlaneGeometry(...size), material);
    one.strength = (value) => {
      material.uniforms.strength.value = value;
    };
    return one;
  }

  draw(number) {
    const { fps, frames } = this.order;
    const moment = number / fps,
      seconds = frames / fps;
    this.background.material.uniforms.share.value = moment / seconds;
    for (const { placed, at } of this.parts) {
      const shown = eased((moment - at) / 0.45);
      placed.put(Math.round(placed.left), Math.round(placed.top) + (1 - shown) * this.height * 0.018, shown);
    }
    this.rule?.(moment);
    this.move(moment, seconds);
    this.renderer.clear();
    this.renderer.render(this.back, this.flatCamera);
    this.renderer.render(this.world, this.camera);
    this.renderer.clearDepth();
    this.renderer.render(this.flat, this.flatCamera);
  }
}

/** A text in lines of at most this width, broken between words only. */
function wrapped(pen, text, width) {
  const lines = [""];
  for (const word of text.split(" ")) {
    const longer = lines.at(-1) ? `${lines.at(-1)} ${word}` : word;
    if (lines.at(-1) && pen.measureText(longer).width > width) lines.push(word);
    else lines[lines.length - 1] = longer;
  }
  return lines;
}

let stage = null;

/** Set a scene up. What is given back is every text on it. */
function prepare(order) {
  stage = new Stage(order);
  stage.move = SCENES[order.scene](stage, order.drawn);
  stage.draw(0);
  return stage.written;
}

/** One picture, as the letters of a JPEG file. */
async function picture(number) {
  stage.draw(number);
  const file = await new Promise((done) => stage.canvas.toBlob(done, "image/jpeg", 0.97));
  return await new Promise((done) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.readAsDataURL(file);
  });
}
