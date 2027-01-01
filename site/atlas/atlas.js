(() => {
  if (
    typeof data === 'undefined' ||
    typeof evidence === 'undefined' ||
    !Array.isArray(data) ||
    !Array.isArray(evidence) ||
    data.length !== 948 ||
    data.length !== evidence.length
  )
    return;
  document.getElementById('atlas').hidden = false;
  document.getElementById('fallback').hidden = true;
  const $ = (id) => document.getElementById(id),
    canvas = $('sky'),
    c = canvas.getContext('2d'),
    slider = $('slider'),
    toggle = $('toggle');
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
  let zoom = 1,
    dx = 0,
    dy = 0,
    hover = -1,
    drag = null,
    moved = false;
  const total = nodes.length,
    lookup = new Map(nodes.map((p) => [p.n, p.i])),
    incoming = nodes.map(() => []);
  nodes.forEach((p) => p.links.forEach((j, k) => incoming[j].push([p.i, evidence[p.i][3][k]])));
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
      size = Math.min(w * 0.95, h * 1.17),
      unit = Math.min(2.5, Math.max(0.76, size / 735) * Math.sqrt(zoom));
    c.clearRect(0, 0, w, h);
    c.lineWidth = 0.7 * unit;
    for (let i = 0; i < N; i++) {
      let p = nodes[i],
        q = Math.sin(t * 0.15 + p.p),
        f = stop ? 1 : Math.min(1, (position - i) / 18),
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
      p.X = (p.X - w / 2) * zoom + w / 2 + dx;
      p.Y = (p.Y - h / 2) * zoom + h / 2 + dy;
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
        if (f < 1 || focus === j || focus === i || (!stop && position - i < 17))
          hot.push([b, d, X, Y, f]);
      }
    }
    c.globalAlpha = 1;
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
      if (f >= 1 || focus === b.i || focus === d.i) {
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
    if (!stop)
      for (let i = Math.max(0, N - 28); i < N; i++) {
        let v = Math.min(1, (position - i) / 29),
          d = nodes[i];
        c.globalAlpha = 0.86 * (1 - v);
        c.lineWidth = 1.25;
        c.beginPath();
        c.arc(d.X, d.Y, (3 + v * 18) * unit, 0, tau);
        c.stroke();
      }
    c.globalAlpha = 1;
    let active = hover >= 0 ? hover : focus;
    if (active >= 0 && active < N) {
      const p = nodes[active];
      c.globalAlpha = focus >= 0 ? 0.66 : 0.3;
      c.fillStyle = '#08090a';
      c.fillRect(0, 0, w, h);
      c.fillStyle = '#fff';
      c.globalAlpha = 1;
      if (focus >= 0 && hover < 0) {
        let X = Math.max(6, Math.min(w - 80, p.X + 21)),
          Y = p.Y > 64 ? p.Y - 44 : p.Y + 24;
        c.fillRect(X, Y, 72, 27);
        c.font = 'bold 13px Menlo, monospace';
        c.fillStyle = '#08090a';
        c.textAlign = 'center';
        c.fillText('#' + p.n, X + 36, Y + 18);
        c.fillStyle = '#fff';
      }
      for (let j of [...p.links, ...incoming[active].map((a) => a[0])]) {
        if (j >= N) continue;
        let v = nodes[j];
        c.globalAlpha = 0.95;
        c.lineWidth = 1.25;
        c.beginPath();
        c.moveTo(p.X, p.Y);
        c.lineTo(v.X, v.Y);
        c.stroke();
        dot(v.X, v.Y, 3.6 * unit);
      }
      dot(p.X, p.Y, 4);
      c.lineWidth = 2;
      c.beginPath();
      c.arc(p.X, p.Y, 10, 0, tau);
      c.stroke();
    }
    c.globalAlpha = 1;
    slider.value = N;
    slider.setAttribute('aria-valuetext', 'Merge ' + N + ', pull request ' + nodes[N - 1].n);
    $('meter').textContent = N + ' / ' + total;
    $('day').textContent = evidence[N - 1][1];
    $('prev').disabled = N === 1;
    $('next').disabled = N === total;
  }
  const search = $('search'),
    results = $('results'),
    detail = $('detail'),
    tip = $('tip');
  function hideTip() {
    hover = -1;
    tip.hidden = true;
  }
  function state(paused) {
    stop = paused;
    toggle.textContent = stop ? '▶' : 'Ⅱ';
    toggle.setAttribute('aria-label', stop ? 'Play replay' : 'Pause replay');
    hideTip();
    draw();
  }
  function fit() {
    zoom = 1;
    canvas.classList.remove("zoomed");
    dx = dy = 0;
    draw();
  }
  function clear() {
    document.querySelector('.map').removeAttribute('id');
    focus = -1;
    detail.hidden = true;
    $('welcome').hidden = false;
    history.replaceState(null, '', location.href.split('#')[0]);
    hideTip();
    draw();
  }
  function button(i, file) {
    let b = document.createElement('button'),
      label = document.createElement('div'),
      id = document.createElement('span');
    label.textContent = evidence[i][2];
    id.textContent = '#' + nodes[i].n;
    if (file) {
      let sub = document.createElement('small');
      sub.textContent = file;
      label.append(sub);
    }
    b.append(label, id);
    b.onclick = () => select(i);
    return b;
  }
  function select(i, at = count) {
    if (!nodes[i]) return;
    search.value = '';
    results.hidden = true;
    focus = i;
    count = Math.max(i + 1, at);
    state(true);
    const p = nodes[i],
      [sha, date, title, files] = evidence[i];
    if (p.X < 22 || p.X > w - 22 || p.Y < 20 || p.Y > h - 50) {
      dx += w / 2 - p.X;
      dy += h / 2 - p.Y;
      draw();
    }
    $('welcome').hidden = true;
    detail.hidden = false;
    $('stamp').textContent = '#' + p.n + '  ·  ' + date + '  ·  ' + sha;
    $('title').textContent = title;
    $('open').href = link(i);
    let list = $('links');
    list.replaceChildren();
    for (let [label, items] of [
      ['Earlier changes', p.links.map((j, k) => [j, files[k]])],
      ['Later changes', incoming[i]],
    ]) {
      if (!items.length) continue;
      let head = document.createElement('h2');
      head.textContent = label + ' · same file';
      list.append(head);
      items.forEach(([j, file]) => list.append(button(j, file)));
    }
    if (!list.children.length) list.textContent = 'No shared file links in this replay.';
    detail.scrollTop = 0;
    document.querySelector('.map').id = 'pr-' + p.n;
    history.replaceState(null, '', '#pr-' + p.n);
    if (
      matchMedia('(max-width:800px)').matches &&
      $('title').getBoundingClientRect().bottom > innerHeight
    )
      $('searchbox').scrollIntoView({ block: 'center' });
  }
  function seek(n) {
    select(n - 1, n);
  }
  function navigate() {
    let m = location.hash.match(/^#pr-(\d+)$/);
    if (m && lookup.has(+m[1])) select(lookup.get(+m[1]), total);
  }
  $('clear').onclick = () => {
    clear();
    fit();
    search.focus({ preventScroll: true });
  };
  $('latest').onclick = () => {
    clear();
    count = total;
    fit();
    state(true);
  };
  $('prev').onclick = () => seek(Math.floor(count) - 1);
  $('next').onclick = () => seek(Math.floor(count) + 1);
  slider.oninput = () => seek(+slider.value);
  toggle.onclick = () => {
    if (stop) {
      clear();
      if (count >= total) count = 1;
      position = count;
      state(false);
    } else state(true);
  };
  document
    .querySelectorAll('[data-id]')
    .forEach((b) => (b.onclick = () => select(lookup.get(+b.dataset.id), total)));
  search.oninput = () => {
    let q = search.value.trim().replace(/^#/, '').toLowerCase();
    results.hidden = !q;
    results.replaceChildren();
    if (!q) return;
    let matches = nodes.filter((p) =>
      /^\d+$/.test(q) ? p.n === +q : evidence[p.i][2].toLowerCase().includes(q),
    );
    matches.reverse().forEach((p) => results.append(button(p.i)));
    if (!matches.length) results.textContent = 'No matching change.';
  };
  search.onfocus = search.oninput;
  search.onkeydown = (e) => {
    if (e.key === 'Enter' && results.firstElementChild) {
      e.preventDefault();
      results.firstElementChild.click();
      $('clear').focus({ preventScroll: true });
    }
  };
  document.addEventListener('pointerdown', (e) => {
    if (!$('searchbox').contains(e.target)) results.hidden = true;
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (!results.hidden) {
        search.value = '';
        results.hidden = true;
      } else {
        clear();
        fit();
      }
    }
  });
  function magnify(f, x = w / 2, y = h / 2) {
    let z = Math.max(0.65, Math.min(6, zoom * f)),
      r = z / zoom;
    dx = dx * r + (x - w / 2) * (1 - r);
    dy = dy * r + (y - h / 2) * (1 - r);
    zoom = z;
    canvas.classList.toggle("zoomed", zoom > 1);
    hideTip();
    draw();
  }
  $('minus').onclick = () => magnify(0.77);
  $('plus').onclick = () => magnify(1.3);
  $('fit').onclick = fit;
  canvas.onwheel = (e) => {
    if (e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    magnify(Math.exp(-e.deltaY * 0.0015), e.offsetX, e.offsetY);
  };
  function closest(x, y) {
    let min = 18,
      hit = -1;
    for (let i = 0; i < Math.floor(count); i++) {
      let d = nodes[i],
        l = Math.hypot(x - d.X, y - d.Y);
      if (l < min) {
        min = l;
        hit = i;
      }
    }
    return hit;
  }
  canvas.onpointerdown = (e) => {
    drag = [e.clientX, e.clientY, dx, dy];
    moved = false;
    canvas.setPointerCapture(e.pointerId);
    hideTip();
  };
  canvas.onpointermove = (e) => {
    if (drag) {
      let x = e.clientX - drag[0],
        y = e.clientY - drag[1];
      if (Math.hypot(x, y) > 4) moved = true;
      if (moved) {
        dx = x + drag[2];
        dy = y + drag[3];
        canvas.style.cursor = 'grabbing';
        draw();
      }
      return;
    }
    let x = e.offsetX,
      y = e.offsetY;
    hover = closest(x, y);
    canvas.style.cursor = hover < 0 ? 'grab' : 'pointer';
    if (hover < 0) hideTip();
    else {
      tip.hidden = false;
      tip.textContent = '#' + nodes[hover].n + ' · ' + evidence[hover][2];
      tip.style.left = Math.max(0, Math.min(w - tip.offsetWidth - 5, x + 14)) + 'px';
      tip.style.top = Math.max(5, y - tip.offsetHeight - 14) + 'px';
    }
    if (stop) draw();
  };
  canvas.onpointerup = (e) => {
    drag = null;
    canvas.style.cursor = 'grab';
    if (!moved) {
      let i = closest(e.offsetX, e.offsetY);
      if (i >= 0) select(i);
      else clear();
    }
  };
  canvas.onpointercancel = () => (drag = null);
  canvas.onpointerleave = () => {
    hideTip();
    draw();
  };
  function tick(now) {
    if (!stop && !document.hidden && now - last >= 32) {
      let dt = Math.min(0.08, (now - last) / 1000);
      last = now;
      clock += dt;
      if (hover < 0 && !drag) position += dt * 20;
      else clock -= dt;
      count = Math.min(total, position);
      draw();
      position = Math.min(position, total + 30);
    }
    requestAnimationFrame(tick);
  }
  window.onhashchange = navigate;
  state(stop);
  navigate();
  requestAnimationFrame(tick);
})();
