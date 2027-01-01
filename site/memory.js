(() => {
  const $ = (id) => document.getElementById(id),
    canvas = $('sky'),
    c = canvas.getContext('2d'),
    slider = $('slider'),
    toggle = $('toggle'),
    badge = $('inspect'),
    pr = $('pr'),
    player = $('player'),
    video = player.querySelector('video');
  // Tab can land on a partially visible button at the bottom of the screen.
  // Reveal the whole transport, including the focus outline and the slider.
  const transport = toggle.closest('.transport');
  transport.addEventListener('focusin', () => {
    transport.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  });
  let seed = 777,
    rand = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296,
    tau = Math.PI * 2;
  let centers = [
    [0.59, 0.24, 0.22, 0.18],
    [0.39, 0.68, 0.28, 0.19],
    [0.78, 0.66, 0.21, 0.14],
    [0.65, 0.48, 0.21, 0.19],
    [0.42, 0.42, 0.13, 0.11],
    [0.27, 0.29, 0.13, 0.14],
  ];
  let nodes = data.map(([n, g, links], i) => {
    let [x, y, w, h] = centers[g],
      a = rand() * tau,
      r = Math.sqrt(rand()),
      z = rand() * 2 - 1;
    let theta = a + 0.17 * Math.sin(5 * a) + r * 0.56;
    return {
      n,
      links,
      x: x + w * Math.cos(theta) * r,
      y: y + h * Math.sin(theta) * r,
      z,
      r: 0.7 + rand() ** 4 * 2.5,
      p: rand() * tau,
      i,
    };
  });
  let reduced = matchMedia('(prefers-reduced-motion: reduce)').matches,
    stop = reduced,
    count = reduced ? 948 : 370,
    clock = 0,
    position = 370,
    last = 0,
    px = 0,
    py = 0,
    focus = -1,
    w,
    h,
    rat,
    shown = true;
  let link = (i) => 'https://github.com/bigthonk/exograph/pull/' + nodes[i].n;
  function resize() {
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    rat = Math.min(2, devicePixelRatio);
    canvas.width = w * rat;
    canvas.height = h * rat;
    c.setTransform(rat, 0, 0, rat, 0, 0);
  }
  new ResizeObserver(() => {
    resize();
    draw();
  }).observe(canvas);
  resize();
  function dot(x, y, r) {
    c.beginPath();
    c.arc(x, y, r, 0, tau);
    c.fill();
  }
  function draw() {
    const t = clock,
      N = Math.floor(count),
      size = Math.min(w, h * 1.31),
      unit = Math.min(1.45, Math.max(0.71, size / 815));
    c.clearRect(0, 0, w, h);
    c.lineWidth = 0.7 * unit;
    for (let i = 0; i < N; i++) {
      let p = nodes[i],
        q = Math.sin(t * 0.15 + p.p),
        f = Math.min(1, (count - i) / 18),
        x = (p.x - 0.5) * size,
        y = (p.y - 0.5) * size * 0.84,
        a = 0.07 * Math.sin(t * 0.22) + 0.18 * p.z + 0.06 * px;
      p.X =
        w * 0.506 +
        x * Math.cos(a) -
        y * Math.sin(a) +
        size * (p.z * (Math.sin(t * 0.25) * 0.047 + px * 0.04) + 0.015 * q);
      p.Y =
        h * 0.52 +
        y * Math.cos(a) +
        x * Math.sin(a) +
        size * (p.z * (Math.cos(t * 0.26) * 0.055 + py * 0.04) + 0.016 * Math.cos(t * 0.46 + p.p));
      if (f < 1 && p.links.length) {
        let m = nodes[p.links[0]];
        p.X += (m.X - p.X) * (1 - f) ** 3;
        p.Y += (m.Y - p.Y) * (1 - f) ** 3;
      }
    }
    let paths = [new Path2D(), new Path2D(), new Path2D()],
      hot = [];
    for (let i = 0; i < N; i++) {
      let d = nodes[i];
      for (let j of d.links) {
        let b = nodes[j],
          dist = Math.hypot(d.X - b.X, d.Y - b.Y),
          path = paths[dist > size * 0.34 ? 0 : dist > size * 0.16 ? 1 : 2];
        let X = (b.X + d.X) / 2 - (d.Y - b.Y) * 0.11,
          Y = (b.Y + d.Y) / 2 + (d.X - b.X) * 0.11;
        path.moveTo(b.X, b.Y);
        path.quadraticCurveTo(X, Y, d.X, d.Y);
        let f = (t * 0.62 + i * 13.79 + j * 7.67) % 21;
        if (f < 1 || focus === j || focus === i || count - i < 17) hot.push([b, d, X, Y, f]);
      }
    }
    c.strokeStyle = '#e1e8ef';
    for (let i = 0; i < 3; i++) {
      c.globalAlpha = [0.135, 0.23, 0.34][i];
      c.stroke(paths[i]);
    }
    c.fillStyle = '#f6faff';
    for (let i = 0; i < N; i++) {
      let d = nodes[i],
        r = d.r * unit;
      c.globalAlpha = 0.66 + 0.25 * d.z + 0.09 * Math.cos(t * 1.8 + d.p);
      dot(d.X, d.Y, r);
      if (r > 1.65) {
        c.globalAlpha = 0.065;
        dot(d.X, d.Y, r * 2.4);
      }
    }
    c.strokeStyle = '#fff';
    c.fillStyle = '#fff';
    for (let [b, d, x, y, f] of hot) {
      if (f >= 1) {
        c.globalAlpha = 0.76;
        c.lineWidth = 1.2 * unit;
        c.beginPath();
        c.moveTo(b.X, b.Y);
        c.quadraticCurveTo(x, y, d.X, d.Y);
        c.stroke();
        continue;
      }
      let at = (k) => [
        (1 - k) ** 2 * b.X + 2 * (1 - k) * k * x + k * k * d.X,
        (1 - k) ** 2 * b.Y + 2 * (1 - k) * k * y + k * k * d.Y,
      ];
      c.lineWidth = 1.65 * unit;
      for (let k = 0; k < 9; k++) {
        let r = f - k * 0.023;
        if (r < 0) break;
        c.globalAlpha = (1 - k / 9) * 0.98;
        c.beginPath();
        c.moveTo(...at(r));
        c.lineTo(...at(Math.max(0, r - 0.025)));
        c.stroke();
      }
      c.globalAlpha = 0.98;
      dot(...at(f), 2.6 * unit);
      c.globalAlpha = 0.1;
      dot(...at(f), 7 * unit);
    }
    for (let i = Math.max(0, N - 28); i < N; i++) {
      let v = (count - i) / 29,
        d = nodes[i];
      c.globalAlpha = 0.86 * (1 - v);
      c.lineWidth = 1.25;
      c.beginPath();
      c.arc(d.X, d.Y, (3 + v * 18) * unit, 0, tau);
      c.stroke();
    }
    c.globalAlpha = 1;
    slider.value = N;
    slider.style.setProperty('--p', (N / 948) * 100 + '%');
    $('meter').textContent = N + ' / 948';
    let active = focus >= 0 ? focus : N - 1;
    pr.href = link(active);
    pr.textContent = '#' + nodes[active].n + ' ↗';
    if (focus >= 0) {
      let d = nodes[focus];
      badge.hidden = false;
      badge.href = 'atlas/index.html#pr-' + nodes[focus].n;
      badge.textContent = 'Atlas · #' + d.n + ' ↗';
      badge.style.left = Math.max(8, Math.min(w - 183, d.X + 12)) + 'px';
      badge.style.top = Math.max(10, Math.min(h - 40, d.Y - 39)) + 'px';
      c.strokeStyle = 'white';
      c.lineWidth = 2;
      c.beginPath();
      c.arc(d.X, d.Y, 10, 0, tau);
      c.stroke();
    } else badge.hidden = true;
  }
  const detail = $('record');
  function inspect() {
    const idx = focus >= 0 ? focus : Math.floor(count) - 1;
    const [sha, date, title, files] = evidence[idx];
    $('stamp').textContent = date + '    /    ' + sha;
    $('headline').href = link(idx);
    $('headline').textContent = '#' + nodes[idx].n + '  ' + title + ' ↗';
    $('related').replaceChildren();
    if (files.length) {
      let intro = document.createElement('span');
      intro.textContent = 'Earlier changes to the same files';
      $('related').append(intro);
      files.forEach((file, j) => {
        let a = document.createElement('a'),
          id = nodes[idx].links[j];
        a.href = 'atlas/index.html#pr-' + nodes[id].n;
        a.textContent = '#' + nodes[id].n + '   ' + file + ' ↗';
        $('related').append(a);
      });
    }
    detail.hidden = false;
  }
  $('back').onclick = () => {
    detail.hidden = true;
    focus = -1;
    draw();
    toggle.focus();
  };
  function state() {
    toggle.textContent = stop ? '▶' : 'Ⅱ';
    toggle.setAttribute('aria-label', stop ? 'Play replay' : 'Pause replay');
    draw();
  }
  function tick(now) {
    if (!stop && shown && !player.open && now - last >= 32) {
      let dt = Math.min(0.08, (now - last) / 1000);
      last = now;
      clock += dt;
      position += dt * 29;
      if (position > 1064) position = 370;
      count = Math.min(948, position);
      canvas.style.opacity = position > 1006 ? (1064 - position) / 58 : 1;
      draw();
    }
    requestAnimationFrame(tick);
  }
  function pause() {
    stop = true;
    canvas.style.opacity = 1;
    state();
  }
  toggle.onclick = () => {
    detail.hidden = true;
    focus = -1;
    if (!stop) {
      pause();
      return;
    }
    stop = false;
    position = count >= 948 ? 1 : count;
    state();
  };
  slider.oninput = () => {
    count = +slider.value;
    focus = -1;
    pause();
    inspect();
  };
  function point(e) {
    let r = canvas.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }
  canvas.onpointermove = (e) => {
    if (!stop && !reduced) {
      let [x, y] = point(e);
      px = x / w - 0.5;
      py = y / h - 0.5;
    }
    canvas.style.cursor = 'crosshair';
  };
  canvas.onclick = (e) => {
    let [x, y] = point(e),
      dist = 35;
    focus = -1;
    for (let d of nodes.slice(0, Math.floor(count))) {
      let l = Math.hypot(x - d.X, y - d.Y);
      if (l < dist) {
        dist = l;
        focus = d.i;
      }
    }
    pause();
    if (focus >= 0) inspect();
    else detail.hidden = true;
  };
  $('evidence').href = 'https://github.com/bigthonk/exograph/commits/e4bbdf52/';
  $('evidence').textContent = 'Explore the history ↗';
  $('evidence').target = '_blank';
  $('evidence').rel = 'noopener';
  $('evidence').onclick = () => video.pause();
  $('watch').onclick = () => {
    player.showModal();
    video.currentTime = 0;
    video.play().catch(() => {});
  };
  $('closefilm').onclick = () => player.close();
  player.onclose = () => video.pause();
  player.onclick = (e) => {
    if (e.target === player && e.clientY < player.getBoundingClientRect().top) player.close();
  };
  new IntersectionObserver((entries) => {
    shown = entries[0].isIntersecting;
  }).observe(canvas);
  state();
  requestAnimationFrame(tick);
})();
