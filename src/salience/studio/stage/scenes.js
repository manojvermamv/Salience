// The scenes. Each is told only what `salience.studio.scenes` took from the checked words, sets its forms up on the stage
// and gives back what moves them: a plain function of the moment. None of them works out or writes a number itself.
"use strict";

const SCENES = {
  /** The words alone, for a graphic without a scene. */
  plain(stage) {
    stage.look({ units: [2.45, 1.5], high: stage.height });
    return stage.dust(120, 3);
  },

  /** One number in space. It stands there whole from the first moment: a number that counts up says others on its way. */
  number(stage, { figure }) {
    const { free, tints, unit } = stage;
    stage.look({ units: [2.45, 1.5], from: [0, 0.1, 1], high: free.deep, middle: 0.47 });
    const { paper, wide, high } = stage.write(figure, {
      size: unit * 0.22,
      bold: true,
      numbers: true,
      centred: true,
      width: 2.05 * stage.pixels,
      tallest: 1.0 * stage.pixels,
    });
    const slab = new THREE.Group();
    const map = stage.printed(paper);
    const shape = new THREE.PlaneGeometry(paper.width / stage.pixels, paper.height / stage.pixels);
    const layers = 40,
      thick = 0.13;
    for (let at = 0; at < layers; at++) {
      const layer = new THREE.Mesh(shape, stage.ink(map));
      layer.position.z = thick * (at / (layers - 1) - 0.5);
      layer.material.uniforms.side.value = at === layers - 1 ? 0 : 1;
      layer.material.uniforms.tone.value = tints.deep.map((one, number) =>
        mixed(one * 0.55, tints.main[number] * 0.8, at / layers),
      );
      layer.renderOrder = 10 + at;
      slab.add(layer);
    }
    const shade = stage.spot([0.03, 0.09, 0.13], 0.45, [(wide / stage.pixels) * 1.7, (high / stage.pixels) * 2.4]);
    shade.position.z = -thick;
    shade.renderOrder = 5;
    slab.add(shade);
    stage.world.add(slab);
    const { x, y } = stage.centre;
    const spot = new THREE.Vector4(x - wide * 0.52, y - high / 2, x + wide * 0.52, y + high / 2);
    stage.quiet.push(spot);
    const rings = [
      [1.1, 0.93, 0.3, 1],
      [1.06, 1.16, -0.4, -1],
      [1.22, 1.05, 0.04, 1],
    ].map(([radius, lean, turn, way], number) => {
      const holder = new THREE.Group();
      holder.rotation.set(0, 0, turn);
      const ring = new THREE.Group();
      ring.rotation.x = lean;
      const line = new THREE.Mesh(new THREE.TorusGeometry(radius, 0.006, 12, 240), stage.shine(tints.main, spot));
      const bead = new THREE.Mesh(new THREE.SphereGeometry(0.03, 32, 24), stage.shine(tints.light, spot));
      ring.add(line, bead);
      holder.add(ring);
      stage.world.add(holder);
      return { ring, line, bead, radius, way, start: number * 2.2 };
    });
    const dust = stage.dust(260, 3);
    return (moment, seconds) => {
      dust(moment, seconds);
      const come = eased((moment - 0.15) / 0.8);
      slab.rotation.y = mixed(-0.46, -0.2, moment / seconds);
      slab.position.z = -1.6 * (1 - come);
      for (const layer of slab.children)
        (layer.material.uniforms.shown ?? layer.material.uniforms.strength).value =
          layer === shade ? 0.45 * come : come;
      for (const { ring, line, bead, radius, way, start } of rings) {
        const grown = eased((moment - 0.1) / 1.1);
        ring.scale.setScalar(mixed(0.8, 1, grown));
        line.material.uniforms.shown.value = 0.85 * grown;
        bead.material.uniforms.shown.value = grown;
        const turn = start + way * 0.45 * moment;
        bead.position.set(radius * Math.cos(turn), radius * Math.sin(turn), 0);
      }
    };
  },

  /** Columns as tall as their numbers, from the same ground. They grow together, so they are right beside each other in
   * every single picture, and each gets its number only when it has its height. */
  comparison(stage, { items }) {
    const { free, tints, unit } = stage;
    const count = items.length,
      step = free.width / count;
    // A long lens from nearly in front: a column further off would look smaller than it is.
    const names = alike(
      stage,
      items.map(({ label }) => label),
      { size: unit * 0.042, bold: true, centred: true, width: step * 0.92, tallest: unit * 0.1 },
    );
    const figures = alike(
      stage,
      items.map(({ figure }) => figure),
      { size: unit * 0.056, bold: true, numbers: true, centred: true, width: step * 0.92, tallest: unit * 0.15 },
    );
    const under = Math.max(...names.map((name) => name.high)) + unit * 0.035;
    const over = Math.max(...figures.map((figure) => figure.high)) + unit * 0.03;
    const tall = free.height - under - over;
    stage.look({
      units: [free.width / 100, free.height / 100],
      middle: (over + tall) / free.height,
      lens: 9,
      from: [0, 0, 1], // straight ahead: from above, the top of a column would make every one look taller
    });
    const high = tall / stage.pixels,
      wide = Math.min((step / stage.pixels) * 0.5, 2.1);
    const ground = new THREE.Group();
    stage.world.add(ground);
    const columns = items.map(({ share }, number) => {
      const own = high * share;
      const shape = rounded(wide, wide * 0.8, wide * 0.12, own, Math.min(wide * 0.05, own * 0.3));
      const up = shape.getAttribute("position"),
        shades = new Float32Array(up.count * 3);
      for (let at = 0; at < up.count; at++) shades.fill(mixed(0.5, 1.15, up.getY(at) / high), at * 3, at * 3 + 3);
      shape.setAttribute("color", new THREE.BufferAttribute(shades, 3)); // darker at its foot
      const one = new THREE.Mesh(shape, stage.stuff(tints.main, { roughness: 0.25, vertexColors: true }));
      one.position.x = ((number + 0.5 - count / 2) * step) / stage.pixels;
      const shadow = stage.spot([0.02, 0.06, 0.09], 0.7, [wide * 2.1, wide * 1.8]);
      shadow.rotation.x = -PI / 2;
      shadow.position.set(one.position.x + wide * 0.08, 0.002, 0);
      ground.add(shadow, one);
      return one;
    });
    const stands = floor(stage);
    stands.position.z = wide * 0.42;
    ground.add(stands);
    const dust = stage.dust(200, 8);
    return (moment, seconds) => {
      dust(moment, seconds);
      const grown = eased((moment - 0.25) / 1.0);
      ground.rotation.y = mixed(0.1, -0.1, moment / seconds);
      ground.updateMatrixWorld();
      columns.forEach((column, number) => {
        column.visible = grown > 0;
        column.scale.y = Math.max(0.0001, grown);
        const { x } = column.position;
        const top = stage.seen(
          new THREE.Vector3(x, high * items[number].share * grown, 0).applyMatrix4(ground.matrixWorld),
        );
        const foot = stage.seen(new THREE.Vector3(x, 0, 0).applyMatrix4(ground.matrixWorld));
        const name = names[number],
          figure = figures[number];
        const shown = eased((moment - 1.0) / 0.4);
        figure.put(top.x - figure.wide / 2, top.y - figure.high - unit * 0.03 + (1 - shown) * unit * 0.015, shown);
        name.put(
          foot.x - name.wide / 2,
          stage.seen(new THREE.Vector3()).y + unit * 0.035,
          eased((moment - 0.2) / 0.45),
        );
      });
    };
  },

  /** Numbers of several dates as a line, or of five and more places or names as bars. */
  chart(stage, { form, items }) {
    return form === "line" ? line(stage, items) : bars(stage, items);
  },

  /** A globe with something on a path around it. Neither says how large or how far. */
  orbit(stage, { traveller, centre }) {
    const { free, tints, unit } = stage;
    stage.look({ units: [4.2, 3.0], middle: 0.43, from: [0, 0.62, 1] });
    const globe = new THREE.Group();
    globe.rotation.z = 0.3;
    const ball = new THREE.Mesh(
      new THREE.SphereGeometry(1, 96, 64),
      stage.stuff(tints.deep, { roughness: 0.55, metalness: 0.1 }),
    );
    globe.add(ball, net(1.003, tints.light));
    const rim = new THREE.Mesh(
      new THREE.SphereGeometry(1.012, 96, 64),
      new THREE.ShaderMaterial({
        uniforms: { ink: { value: tints.light } },
        vertexShader: `varying vec3 out_, to; void main() { vec4 at = modelViewMatrix * vec4(position, 1.0);
          out_ = normalize(normalMatrix * normal); to = normalize(-at.xyz); gl_Position = projectionMatrix * at; }`,
        fragmentShader: `uniform vec3 ink; varying vec3 out_, to;
          void main() { gl_FragColor = vec4(ink, 0.75 * pow(1.0 - clamp(dot(normalize(out_), normalize(to)), 0.0, 1.0), 2.6)); }`,
        transparent: true,
        depthWrite: false,
      }),
    );
    stage.world.add(globe, rim);
    const radius = 1.95;
    const path = new THREE.Mesh(
      new THREE.TorusGeometry(radius, 0.014, 12, 360),
      new THREE.ShaderMaterial({
        uniforms: { ink: { value: tints.light }, head: { value: 0 }, shown: { value: 0 } },
        vertexShader:
          "varying float turn; void main() { turn = uv.x; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: `uniform vec3 ink; uniform float head, shown; varying float turn;
          void main() { float behind = fract(head - turn); gl_FragColor = vec4(ink, shown * (0.22 + 0.78 * exp(-behind * 7.0))); }`,
        transparent: true,
      }),
    );
    path.rotation.x = -PI / 2;
    const ship = new THREE.Mesh(
      new THREE.SphereGeometry(0.075, 48, 32),
      stage.stuff([1, 1, 1], { emissive: three(tints.light), emissiveIntensity: 0.55 }),
    );
    const shine = stage.spot(tints.light, 0.5, [0.62, 0.62], THREE.AdditiveBlending);
    path.add(ship, shine);
    stage.world.add(path);
    const name = stage.letter(centre, {
      size: unit * 0.056,
      bold: true,
      centred: true,
      width: 1.55 * stage.pixels,
      tallest: 0.8 * stage.pixels,
    });
    const flies = stage.letter(traveller, {
      size: unit * 0.044,
      bold: true,
      centred: true,
      width: free.width * 0.7,
      tallest: unit * 0.11,
      tint: tints.number,
    });
    const dust = stage.dust(420, 6);
    return (moment, seconds) => {
      dust(moment, seconds);
      const come = eased((moment - 0.1) / 0.9);
      globe.rotation.y = 0.5 * (moment / Math.max(seconds, 5)) * 2;
      globe.scale.setScalar(mixed(0.86, 1, come));
      rim.scale.setScalar(mixed(0.86, 1, come));
      // In front all the time, so that it is never hidden and its name never crosses the other one.
      const turn = mixed(1.29, 1.72, moment / seconds) * PI;
      ship.position.set(radius * Math.cos(turn), radius * Math.sin(turn), 0);
      ship.scale.setScalar(Math.max(0.001, eased((moment - 0.3) / 0.5)));
      shine.position.copy(ship.position);
      shine.rotation.x = PI / 2 - 0.55;
      path.material.uniforms.head.value = turn / (2 * PI);
      path.material.uniforms.shown.value = come;
      path.updateMatrixWorld();
      const middle = stage.seen(new THREE.Vector3());
      name.put(
        Math.round(middle.x - name.wide / 2),
        Math.round(middle.y - name.high / 2),
        eased((moment - 0.45) / 0.45),
      );
      const at = stage.seen(ship.getWorldPosition(new THREE.Vector3()));
      const left = clamp(at.x - flies.wide / 2, free.left, free.left + free.width - flies.wide);
      // Under the path, which it would cross otherwise.
      const under = stage.seen(new THREE.Vector3(0, -radius, 0).applyMatrix4(path.matrixWorld)).y;
      flies.put(left, under + unit * 0.03, eased((moment - 0.6) / 0.45));
    };
  },

  /** A model of simple forms that turns once in a while, under its name. */
  object(stage, { thing, form }) {
    const { free, tints, unit } = stage;
    const name = stage.letter(thing, {
      size: unit * 0.06,
      bold: true,
      centred: true,
      width: free.width * 0.92,
      tallest: unit * 0.16,
    });
    name.left = free.left + (free.width - name.wide) / 2;
    name.top = free.top;
    stage.parts.push({ placed: name, at: 0.4 });
    const taken = (name.high + unit * 0.03) / free.deep;
    stage.look({
      high: free.deep,
      units: [2.75, 2.75 / (1 - taken)],
      middle: taken + (1 - taken) / 2,
      from: [0, 0.34, 1],
    });
    const model = FORMS[form](stage);
    const holder = new THREE.Group();
    holder.add(model.group);
    const light = stage.spot(tints.main, 0.3, [5, 5], THREE.AdditiveBlending);
    light.position.z = -1.6;
    const ground = stage.spot([0.02, 0.06, 0.09], 0.7, [model.wide * 2.2, model.wide * 2.2]);
    ground.rotation.x = -PI / 2;
    ground.position.y = -model.high / 2 - 0.12;
    stage.world.add(light, ground, holder);
    const dust = stage.dust(260, 4);
    return (moment, seconds) => {
      dust(moment, seconds);
      const come = eased((moment - 0.1) / 0.9);
      holder.scale.setScalar(Math.max(0.001, mixed(0.8, 1, come)));
      holder.position.y = -0.25 * (1 - come) + 0.03 * Math.sin((moment * PI) / 2);
      model.turns.rotation.y = model.start + 0.42 * moment;
      model.stuff.forEach((one) => {
        one.opacity = come;
      });
      ground.strength(0.7 * come);
      light.strength(0.3 * come);
    };
  },

  /** Dates one behind the other on a path into the distance. The steps are all the same and stand for no time. */
  timeline(stage, { points }) {
    const { free, tints, unit } = stage;
    const count = points.length;
    stage.look({ units: [4.4, 3.4], middle: 0.5, lens: 30, from: [0, 0.42, 1] });
    // Where the points are seen is chosen first, and the path is laid through them, so that none hides another.
    const places = points.map((_, number) => {
      const far = count === 1 ? 0 : number / (count - 1);
      const size = mixed(1, 0.72, far);
      return {
        far,
        size,
        x: free.left + free.width * mixed(0.07, 0.3, far),
        y: free.top + free.height * mixed(0.87, 0.1, Math.pow(far, 0.86)),
      };
    });
    const spots = places.map(({ x, y, far }) => stage.placed(x, y, mixed(0, -2.6, far)));
    const first = spots[0].clone().lerp(spots[1], -0.45),
      last = spots.at(-1).clone().lerp(spots.at(-2), -0.12);
    const way = new THREE.CatmullRomCurve3([first, ...spots, last]);
    const path = new THREE.Mesh(
      new THREE.TubeGeometry(way, 300, 0.026, 12),
      new THREE.ShaderMaterial({
        uniforms: { ink: { value: tints.light }, far: { value: tints.main }, grown: { value: 0 } },
        vertexShader:
          "varying float along; void main() { along = uv.x; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
        fragmentShader: `uniform vec3 ink, far; uniform float grown; varying float along;
          void main() { float ends = smoothstep(0.0, 0.12, along) * (1.0 - smoothstep(0.88, 1.0, along));
            gl_FragColor = vec4(mix(ink, far, along), 0.85 * ends * (1.0 - smoothstep(grown - 0.05, grown, along))); }`,
        transparent: true,
      }),
    );
    stage.world.add(path);
    const stations = points.map(({ when, what }, number) => {
      const { size, x } = places[number];
      const ball = new THREE.Mesh(
        new THREE.SphereGeometry(0.13, 48, 32),
        stage.stuff(tints.light, { emissive: three(tints.main), emissiveIntensity: 0.5 }),
      );
      ball.position.copy(spots[number]);
      const ring = new THREE.Mesh(
        new THREE.TorusGeometry(0.25, 0.013, 12, 96),
        stage.stuff(tints.light, { emissive: three(tints.main), emissiveIntensity: 0.5, transparent: true }),
      );
      ring.position.copy(spots[number]);
      ring.rotation.x = PI / 2;
      stage.world.add(ball, ring);
      const room = free.left + free.width - x - unit * 0.085;
      const slot = (free.height / count) * 0.86;
      return {
        ball,
        ring,
        date: stage.letter(when, {
          size: unit * 0.068 * size,
          bold: true,
          tint: tints.number,
          width: room,
          tallest: slot * 0.55,
        }),
        text: stage.letter(what, { size: unit * 0.05 * size, bold: true, width: room, tallest: slot * 0.5 }),
      };
    });
    const dust = stage.dust(420, 7);
    return (moment, seconds) => {
      dust(moment, seconds);
      path.material.uniforms.grown.value = 1.1 * eased((moment - 0.1) / 1.3);
      stage.world.rotation.y = mixed(0.03, -0.03, moment / seconds);
      stage.world.updateMatrixWorld();
      stations.forEach(({ ball, ring, date, text }, number) => {
        const shown = eased((moment - 0.25 - 0.28 * number) / 0.5);
        ball.scale.setScalar(Math.max(0.001, shown));
        ring.scale.setScalar(Math.max(0.001, shown * (1 + 0.08 * Math.sin(moment * 1.6 + number))));
        const at = stage.seen(ball.getWorldPosition(new THREE.Vector3()));
        const left = at.x + unit * 0.085,
          high = date.high + text.high;
        const top = clamp(at.y - high / 2, free.top, free.top + free.height - high) + (1 - shown) * unit * 0.02;
        date.put(left, top, shown);
        text.put(left, top + date.high, shown);
      });
    };
  },
};

/** Several texts on sheets, all of them as large as the smallest one has to be. */
function alike(stage, texts, style) {
  const size = Math.min(...texts.map((text) => stage.write(text, style).size));
  return texts.map((text) => stage.letter(text, { ...style, size }));
}

/** A line over dates that stand as far apart as they are, with the ground filled below it. It rises from zero as a whole,
 * so in every single picture its points are right beside each other, and the numbers come only when it has its height.
 * They stand under their dates, where the line crosses none of them. */
function line(stage, items) {
  const { free, tints, unit } = stage;
  const apart = Math.min(...items.slice(1).map(({ along }, at) => along - items[at].along));
  const slot = (free.width * apart) / (1 + apart); // the room of one number, half of it at either end
  const style = { bold: true, centred: true, width: slot * 0.84 };
  const names = alike(
    stage,
    items.map(({ label }) => label),
    { ...style, size: unit * 0.05, tallest: unit * 0.12 },
  );
  const figures = alike(
    stage,
    items.map(({ figure }) => figure),
    { ...style, size: unit * 0.052, numbers: true, tallest: unit * 0.17 },
  );
  const [named, counted] = [names, figures].map((some) => Math.max(...some.map(({ high }) => high)));
  const [over, gap] = [unit * 0.03, unit * 0.03];
  const tall = free.height - over - gap - named - counted;
  stage.look({ units: [free.width / 100, free.height / 100], middle: (over + tall) / free.height, lens: 9 });
  const high = tall / stage.pixels;
  const across = items.map(({ along }) => ((along - 0.5) * (free.width - slot)) / stage.pixels);
  const ground = new THREE.Group();
  stage.world.add(ground);

  const under = new THREE.BufferGeometry();
  const spots = items.flatMap(({ share }, at) => [across[at], 0, 0, across[at], high * share, 0]);
  const shades = items.flatMap(({ share }) => [0.35, 0.35 + 0.65 * share].flatMap((bright) => tints.main.map((one) => one * bright)));
  const faces = items.slice(1).flatMap((_, at) => [2 * at, 2 * at + 2, 2 * at + 1, 2 * at + 1, 2 * at + 2, 2 * at + 3]);
  under.setAttribute("position", new THREE.Float32BufferAttribute(spots, 3));
  under.setAttribute("color", new THREE.Float32BufferAttribute(shades, 3));
  under.setIndex(faces);
  const filled = new THREE.Mesh(under, new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.6 }));
  const shine = { emissive: three(tints.light), emissiveIntensity: 0.55 };
  const thick = (unit * 0.0045) / stage.pixels;
  const parts = items.slice(1).map(() => {
    const part = new THREE.Mesh(new THREE.CylinderGeometry(thick, thick, 1, 24), stage.stuff(tints.light, shine));
    ground.add(part);
    return part;
  });
  const beads = items.map(() => {
    const bead = new THREE.Mesh(new THREE.SphereGeometry(thick * 2.6, 48, 32), stage.stuff([1, 1, 1], shine));
    ground.add(bead);
    return bead;
  });
  ground.add(filled, floor(stage));
  const dust = stage.dust(200, 8);
  return (moment, seconds) => {
    dust(moment, seconds);
    const grown = eased((moment - 0.25) / 1.1);
    filled.scale.y = Math.max(0.0001, grown);
    beads.forEach((bead, at) => bead.position.set(across[at], high * items[at].share * grown, 0));
    parts.forEach((part, at) => {
      const way = beads[at + 1].position.clone().sub(beads[at].position);
      part.position.copy(beads[at].position).addScaledVector(way, 0.5);
      part.scale.y = way.length();
      part.rotation.z = Math.atan2(way.y, way.x) - PI / 2;
    });
    items.forEach((_, at) => {
      const foot = stage.seen(new THREE.Vector3(across[at], 0, 0));
      names[at].put(foot.x - names[at].wide / 2, foot.y + gap, eased((moment - 0.2) / 0.45));
      const shown = eased((moment - 1.1) / 0.4);
      const top = foot.y + gap + named + (1 - shown) * unit * 0.015;
      figures[at].put(foot.x - figures[at].wide / 2, top, shown);
    });
  };
}

/** Bars one under the other from the same edge, as long as their numbers, each with its name before and its number behind
 * it. They grow together. */
function bars(stage, items) {
  const { free, tints, unit } = stage;
  const row = free.height / items.length;
  const style = { bold: true, tallest: row * 0.84 };
  const names = alike(
    stage,
    items.map(({ label }) => label),
    { ...style, size: unit * 0.044, width: free.width * 0.27 },
  );
  const figures = alike(
    stage,
    items.map(({ figure }) => figure),
    { ...style, size: unit * 0.044, numbers: true, width: free.width * 0.3 },
  );
  const [before, behind] = [names, figures].map((some) => Math.max(...some.map(({ wide }) => wide)) + unit * 0.028);
  const inset = unit * 0.02; // below the words, which stand as far in
  const long = free.width - inset - before - behind;
  stage.look({ units: [free.width / 100, free.height / 100], lens: 9 });
  const edge = (inset + before - free.width / 2) / stage.pixels;
  const [wide, thick] = [long / stage.pixels, (row * 0.56) / stage.pixels];
  const all = items.map(({ share }, at) => {
    const own = wide * share;
    const shape = rounded(thick, thick * 0.6, thick * 0.12, own, Math.min(thick * 0.06, own * 0.3));
    const along = shape.getAttribute("position"),
      shades = new Float32Array(along.count * 3);
    for (let spot = 0; spot < along.count; spot++) {
      shades.fill(mixed(0.8, 1.35, along.getY(spot) / wide), spot * 3, spot * 3 + 3);
    }
    shape.setAttribute("color", new THREE.BufferAttribute(shades, 3));
    const one = new THREE.Mesh(shape, stage.stuff(tints.main, { roughness: 0.25, vertexColors: true }));
    one.rotation.z = -PI / 2;
    one.position.set(edge, ((items.length / 2 - at - 0.5) * row) / stage.pixels, 0);
    stage.world.add(one);
    return one;
  });
  const dust = stage.dust(200, 8);
  return (moment, seconds) => {
    dust(moment, seconds);
    const grown = eased((moment - 0.25) / 1.1);
    all.forEach((one, at) => {
      one.visible = grown > 0;
      one.scale.y = Math.max(0.0001, grown);
      const end = stage.seen(new THREE.Vector3(edge + wide * items[at].share * grown, one.position.y, 0));
      names[at].put(free.left + inset, end.y - names[at].high / 2, eased((moment - 0.2) / 0.45));
      const shown = eased((moment - 1.1) / 0.4);
      figures[at].put(end.x + unit * 0.02 - (1 - shown) * unit * 0.015, end.y - figures[at].high / 2, shown);
    });
  };
}

/** The line on which a chart stands. */
function floor(stage) {
  return new THREE.Mesh(
    new THREE.BoxGeometry((stage.free.width * 0.97) / stage.pixels, 0.025, 0.025),
    new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.35 }),
  );
}

// --- Forms

/** A block with round corners from its foot to exactly so high. */
function rounded(wide, deep, corner, high = 1, soft = 0) {
  const shape = new THREE.Shape();
  const [x, y] = [wide / 2 - soft, deep / 2 - soft];
  shape.moveTo(-x + corner, -y);
  shape.lineTo(x - corner, -y).quadraticCurveTo(x, -y, x, -y + corner);
  shape.lineTo(x, y - corner).quadraticCurveTo(x, y, x - corner, y);
  shape.lineTo(-x + corner, y).quadraticCurveTo(-x, y, -x, y - corner);
  shape.lineTo(-x, -y + corner).quadraticCurveTo(-x, -y, -x + corner, -y);
  const bevel = { bevelEnabled: soft > 0, bevelSize: soft, bevelThickness: soft, bevelSegments: 6 };
  return new THREE.ExtrudeGeometry(shape, { depth: high - 2 * soft, curveSegments: 16, ...bevel })
    .translate(0, 0, soft)
    .rotateX(-PI / 2);
}

/** Lines around a ball, every 20 degrees, so that it is seen to turn. */
function net(radius, rgb) {
  const spots = [];
  const spot = (up, around) =>
    spots.push(
      radius * Math.cos(up) * Math.cos(around),
      radius * Math.sin(up),
      radius * Math.cos(up) * Math.sin(around),
    );
  for (let line = -4; line <= 4; line++) {
    for (let at = 0; at < 120; at++) [at, at + 1].forEach((one) => spot((line * PI) / 9, (one * PI) / 60));
  }
  for (let line = 0; line < 18; line++) {
    for (let at = -40; at < 40; at++) [at, at + 1].forEach((one) => spot((one * PI) / 90, (line * PI) / 9));
  }
  const shape = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(spots, 3));
  return new THREE.LineSegments(
    shape,
    new THREE.LineBasicMaterial({ color: three(rgb), transparent: true, opacity: 0.16 }),
  );
}

/** A model that leans while it turns around its own middle. */
function aslant(turns, ahead, aside) {
  const group = new THREE.Group();
  group.rotation.set(ahead, 0, aside);
  group.add(turns);
  return { group, turns };
}

/** A solid of turning: its outline as pairs of how wide and how high. */
const turned = (outline, stuff) =>
  new THREE.Mesh(
    new THREE.LatheGeometry(
      outline.map(([wide, high]) => new THREE.Vector2(wide, high)),
      96,
    ),
    stuff,
  );

const FORMS = {
  rocket(stage) {
    const { tints } = stage;
    const white = stage.stuff([0.93, 0.96, 0.98], { roughness: 0.35, metalness: 0.1, transparent: true });
    const blue = stage.stuff(tints.main, { transparent: true });
    const dark = stage.stuff([0.16, 0.22, 0.28], {
      roughness: 0.4,
      metalness: 0.6,
      transparent: true,
      side: THREE.DoubleSide,
    });
    const group = new THREE.Group();
    const nose = Array.from({ length: 25 }, (_, at) => [
      0.29 * Math.sqrt(1 - Math.pow(at / 24, 2)) * (1 - 0.18 * (at / 24)),
      0.72 + 0.62 * (at / 24),
    ]);
    nose[nose.length - 1][0] = 0;
    group.add(
      turned(
        [
          [0.0, -0.95],
          [0.27, -0.95],
          [0.29, -0.9],
          [0.29, 0.72],
        ],
        white,
      ),
      turned(nose, blue),
      turned(
        [
          [0.293, 0.52],
          [0.293, 0.6],
        ],
        blue,
      ),
      turned(
        [
          [0.293, -0.56],
          [0.293, -0.5],
        ],
        blue,
      ),
      turned(
        [
          [0.1, -0.95],
          [0.13, -1.04],
          [0.21, -1.2],
        ],
        dark,
      ),
    );
    const side = new THREE.Shape();
    side.moveTo(0.27, -0.42);
    side.quadraticCurveTo(0.5, -0.62, 0.62, -1.12);
    side.lineTo(0.27, -0.93);
    const fin = new THREE.ExtrudeGeometry(side, {
      depth: 0.04,
      bevelEnabled: true,
      bevelSize: 0.012,
      bevelThickness: 0.012,
      bevelSegments: 3,
    }).translate(0, 0, -0.02);
    for (let number = 0; number < 4; number++) {
      const one = new THREE.Mesh(fin, blue);
      one.rotation.y = (number * PI) / 2;
      group.add(one);
    }
    // It turns around its own length, and stands a little aslant.
    return { ...aslant(group, 0, -0.14), stuff: [white, blue, dark], wide: 0.9, high: 2.5, start: 0.35 };
  },

  spacecraft(stage) {
    const { tints } = stage;
    const white = stage.stuff([0.92, 0.95, 0.97], {
      roughness: 0.4,
      metalness: 0.15,
      transparent: true,
      side: THREE.DoubleSide,
    });
    const gold = stage.stuff([0.86, 0.72, 0.42], { roughness: 0.38, metalness: 0.55, transparent: true });
    const cell = stage.stuff(colour(stage.order.hue + 0.05, 0.72, 0.45), {
      roughness: 0.22,
      metalness: 0.5,
      transparent: true,
    });
    const frame = stage.stuff([0.7, 0.78, 0.82], { metalness: 0.5, transparent: true });
    const group = new THREE.Group();
    const add = (shape, stuff, x = 0, y = 0, z = 0) => {
      const one = new THREE.Mesh(shape, stuff);
      one.position.set(x, y, z);
      group.add(one);
      return one;
    };
    add(rounded(0.5, 0.5, 0.05).scale(1, 0.72, 1), gold, 0, -0.42);
    add(new THREE.CylinderGeometry(0.17, 0.2, 0.12, 64), frame, 0, 0.36);
    const dish = Array.from({ length: 21 }, (_, at) => [0.42 * (at / 20), 0.2 * Math.pow(at / 20, 2)]);
    const plate = turned(dish, white);
    plate.position.y = 0.42;
    group.add(plate);
    add(new THREE.CylinderGeometry(0.012, 0.012, 0.34, 16), frame, 0, 0.6);
    add(new THREE.SphereGeometry(0.03, 24, 16), frame, 0, 0.77);
    for (const way of [-1, 1]) {
      add(new THREE.CylinderGeometry(0.018, 0.018, 0.24, 16).rotateZ(PI / 2), frame, way * 0.36, -0.06);
      for (let number = 0; number < 3; number++) {
        const x = way * (0.66 + number * 0.37);
        add(new THREE.BoxGeometry(0.35, 0.5, 0.02), frame, x, -0.06);
        for (let row = 0; row < 3; row++) {
          for (const half of [-1, 1])
            add(new THREE.BoxGeometry(0.155, 0.146, 0.026), cell, x + half * 0.083, -0.06 + (row - 1) * 0.16);
        }
      }
    }
    return { ...aslant(group, 0.15, 0.14), stuff: [white, gold, cell, frame], wide: 2.2, high: 1.5, start: -0.75 };
  },

  chip(stage) {
    const { tints } = stage;
    const board = stage.stuff(colour(stage.order.hue + 0.02, 0.65, 0.3), {
      roughness: 0.45,
      metalness: 0.2,
      transparent: true,
    });
    const metal = stage.stuff([0.8, 0.86, 0.9], { roughness: 0.22, metalness: 0.75, transparent: true });
    const core = stage.stuff(tints.main, {
      roughness: 0.2,
      metalness: 0.45,
      emissive: three(tints.main),
      emissiveIntensity: 0.05,
      transparent: true,
    });
    const line = stage.stuff(tints.light, { emissive: three(tints.light), emissiveIntensity: 0.5, transparent: true });
    const group = new THREE.Group();
    const add = (shape, stuff, x, y, z) => {
      const one = new THREE.Mesh(shape, stuff);
      one.position.set(x, y, z);
      group.add(one);
      return one;
    };
    add(rounded(1.7, 1.7, 0.1).scale(1, 0.12, 1), board, 0, -0.06, 0);
    add(rounded(0.98, 0.98, 0.07).scale(1, 0.09, 1), metal, 0, 0.06, 0);
    add(rounded(0.72, 0.72, 0.05).scale(1, 0.05, 1), core, 0, 0.145, 0);
    const pins = 11;
    for (let side = 0; side < 4; side++) {
      const edge = new THREE.Group();
      edge.rotation.y = (side * PI) / 2;
      for (let number = 0; number < pins; number++) {
        const x = (number - (pins - 1) / 2) * 0.14;
        const pin = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.04, 0.2), metal);
        pin.position.set(x, 0, 0.93);
        edge.add(pin);
        // Conductors from the pins to the middle, the outer ones with a bend.
        const inner = x * 0.52;
        const path = new THREE.CatmullRomCurve3(
          [
            [x, 0.8],
            [x, 0.7],
            [inner, 0.58],
            [inner, 0.5],
          ].map(([a, z]) => new THREE.Vector3(a, 0.064, z)),
          false,
          "catmullrom",
          0.1,
        );
        edge.add(new THREE.Mesh(new THREE.TubeGeometry(path, 24, 0.008, 6), line));
      }
      group.add(edge);
    }
    return { ...aslant(group, 0.45, -0.1), stuff: [board, metal, core, line], wide: 2, high: 1.3, start: 0.6 };
  },
};
