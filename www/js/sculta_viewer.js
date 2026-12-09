/* =====================================================================
   KyrosSculta — built-in Sculta DSL + interactive 3D hologram viewer
   ---------------------------------------------------------------------
   DSL (millimetre units):
     box(w, d, h)            cyl(r, h)             sphere(r)
     translate(obj, [x,y,z]) rotate(obj, [rx,ry,rz])   // degrees
     union(a, b)             cut(a, b)             fillet(obj, r)
   Three.js, OrbitControls, STLExporter & GLTFExporter are bundled in
   www/js/vendor, so this runs 100% offline inside the APK.
   ===================================================================== */
(function () {
  var V = window.THREE;
  if (!V) {
    window.KyrosSculta = { available: false, mount: function () { return null; }, demo: function () { return ""; } };
    return;
  }

  /* ---------------- tokenizer ---------------- */
  function tokenize(src) {
    var t = [], i = 0, n = src.length;
    while (i < n) {
      var c = src[i];
      if (/\s/.test(c)) { i++; continue; }
      if (c === "/" && src[i + 1] === "/") { while (i < n && src[i] !== "\n") i++; continue; }
      if (c === "#") { while (i < n && src[i] !== "\n") i++; continue; }
      if (c === ";" || c === "," || c === "(" || c === ")" || c === "[" || c === "]" || c === "=") {
        t.push({ type: c }); i++; continue;
      }
      if (/[0-9\-.]/.test(c)) {
        var m = /^-?\d+(\.\d+)?/.exec(src.slice(i));
        if (m) { t.push({ type: "num", v: parseFloat(m[0]) }); i += m[0].length; continue; }
      }
      if (/[A-Za-z_]/.test(c)) {
        var id = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
        t.push({ type: "ident", v: id[0] }); i += id[0].length; continue;
      }
      if (c === '"' || c === "'") {
        var q = c, j = i + 1, out = "";
        while (j < n && src[j] !== q) { out += src[j]; j++; }
        t.push({ type: "str", v: out }); i = j + 1; continue;
      }
      throw new Error("Unexpected character '" + c + "' at " + i);
    }
    return t;
  }

  /* ---------------- parser ---------------- */
  function parse(src) {
    var toks = tokenize(src || "");
    var pos = 0;
    var env = {};
    var last = null;

    function peek() { return toks[pos]; }
    function next() { return toks[pos++]; }
    function expect(type) {
      var tk = next();
      if (!tk || tk.type !== type) throw new Error("Expected '" + type + "'");
      return tk;
    }

    function parseExpr() {
      var tk = peek();
      if (!tk) throw new Error("Unexpected end of Sculta source");
      if (tk.type === "num") { pos++; return { type: "num", v: tk.v }; }
      if (tk.type === "str") { pos++; return { type: "str", v: tk.v }; }
      if (tk.type === "[") {
        pos++;
        var arr = [];
        while (peek() && peek().type !== "]") {
          arr.push(parseExpr());
          if (peek() && peek().type === ",") pos++;
        }
        expect("]");
        return { type: "array", items: arr };
      }
      if (tk.type === "ident") {
        pos++;
        if (peek() && peek().type === "(") {
          pos++;
          var args = [];
          while (peek() && peek().type !== ")") {
            args.push(parseExpr());
            if (peek() && peek().type === ",") pos++;
          }
          expect(")");
          return { type: "call", name: tk.v, args: args };
        }
        return { type: "var", name: tk.v };
      }
      throw new Error("Unexpected token " + JSON.stringify(tk));
    }

    while (pos < toks.length) {
      if (peek().type === ";") { pos++; continue; }
      if (peek().type === "ident" && toks[pos + 1] && toks[pos + 1].type === "=") {
        var name = next().v;
        expect("=");
        var value = parseExpr();
        env[name] = value;
        last = value;
        if (peek() && peek().type === ";") pos++;
      } else {
        last = parseExpr();
        if (peek() && peek().type === ";") pos++;
      }
    }
    return { env: env, result: last };
  }

  /* ---------------- geometry builders ---------------- */
  function material() {
    return new V.MeshStandardMaterial({
      color: 0x20C8F5,
      emissive: 0x0a4a63,
      emissiveIntensity: 0.85,
      metalness: 0.62,
      roughness: 0.28,
      transparent: true,
      opacity: 0.94,
      side: V.DoubleSide
    });
  }
  function mesh(geo) {
    var m = new V.Mesh(geo, material());
    m.userData.scultaMesh = true;
    return m;
  }
  function vec(v) {
    if (!Array.isArray(v)) throw new Error("Expected an array of 3 numbers, e.g. [x, y, z]");
    return new V.Vector3(Number(v[0]) || 0, Number(v[1]) || 0, Number(v[2]) || 0);
  }
  function applyStencilCut(group, a, b) {
    a.traverse(function (m) {
      if (!m.isMesh) return;
      var mt = m.material;
      mt.stencilWrite = true;
      mt.stencilRef = 0;
      mt.stencilFunc = V.NotEqualStencilFunc;
      mt.stencilFail = V.KeepStencilOp;
      mt.stencilZFail = V.KeepStencilOp;
      mt.stencilZPass = V.KeepStencilOp;
      m.renderOrder = 2;
    });

    [["back", V.BackSide, V.IncrementWrapStencilOp],
     ["front", V.FrontSide, V.DecrementWrapStencilOp]].forEach(function (spec, idx) {
      var clone = b.clone(true);
      clone.traverse(function (m) {
        if (!m.isMesh) return;
        m.material = new V.MeshBasicMaterial({
          colorWrite: false,
          depthWrite: false,
          depthTest: false,
          side: spec[1]
        });
        m.material.stencilWrite = true;
        m.material.stencilFunc = V.AlwaysStencilFunc;
        m.material.stencilZPass = spec[2];
        m.material.stencilFail = V.KeepStencilOp;
        m.material.stencilZFail = V.KeepStencilOp;
        m.renderOrder = idx;
        m.userData.cutter = true;
      });
      group.add(clone);
    });
    group.add(a);
  }

  function evaluate(node, env, cache) {
    cache = cache || {};
    if (!node) return null;
    if (node.type === "num" || node.type === "str") return node.v;
    if (node.type === "var") {
      if (!(node.name in env)) throw new Error("Unknown variable '" + node.name + "'");
      var raw = env[node.name];
      if (raw && raw.type) {
        if (!(node.name in cache)) cache[node.name] = evaluate(raw, env, cache);
        return cache[node.name];
      }
      return raw;
    }
    if (node.type === "array") return node.items.map(function (it) { return evaluate(it, env); });
    if (node.type === "call") {
      var name = node.name;
      var args = node.args.map(function (a) { return evaluate(a, env, cache); });
      switch (name) {
        case "box": {
          var w = +args[0] || 1, d = +args[1] || 1, h = +args[2] || 1;
          var g = new V.BoxGeometry(w, h, d);
          var m = mesh(g);
          m.userData.dims = { type: "box", w: w, d: d, h: h };
          return m;
        }
        case "cyl": {
          var r = +args[0] || 1, hh = +args[1] || 1;
          return mesh(new V.CylinderGeometry(r, r, hh, 40));
        }
        case "sphere": {
          return mesh(new V.SphereGeometry(+args[0] || 1, 40, 28));
        }
        case "translate": {
          var tg = new V.Group();
          tg.position.copy(vec(args[1]));
          tg.add(args[0]);
          return tg;
        }
        case "rotate": {
          var rg = new V.Group();
          var deg = vec(args[1]);
          rg.rotation.set(deg.x * Math.PI / 180, deg.y * Math.PI / 180, deg.z * Math.PI / 180);
          rg.add(args[0]);
          return rg;
        }
        case "union": {
          var ug = new V.Group();
          for (var i = 0; i < args.length; i++) if (args[i]) ug.add(args[i]);
          return ug;
        }
        case "cut": {
          var cg = new V.Group();
          applyStencilCut(cg, args[0], args[1]);
          return cg;
        }
        case "fillet": {
          var obj = args[0], rad = +args[1] || 1;
          if (obj && obj.userData && obj.userData.dims && obj.userData.dims.type === "box" && V.RoundedBoxGeometry) {
            var dd = obj.userData.dims;
            var filletGeo = new V.RoundedBoxGeometry(dd.w, dd.h, dd.d, 3, Math.min(rad, Math.min(dd.w, dd.d, dd.h) / 2));
            var fm = mesh(filletGeo);
            fm.position.copy(obj.position);
            fm.rotation.copy(obj.rotation);
            return fm;
          }
          return obj; // fillet is a no-op for non-box primitives
        }
        default:
          throw new Error("Unknown Sculta function '" + name + "'");
      }
    }
    throw new Error("Cannot evaluate Sculta node " + node.type);
  }

  function build(code) {
    var parsed = parse(code);
    var cache = {};
    var root = evaluate(parsed.result, parsed.env, cache);
    if (!root) throw new Error("No model expression found");
    var sceneRoot = new V.Group();
    sceneRoot.add(root);
    return sceneRoot;
  }

  /* ---------------- viewer ---------------- */
  function download(filename, blob) {
    try {
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(url); a.remove(); }, 4000);
    } catch (e) {
      try { alert("Export unavailable inside this WebView."); } catch (_) {}
    }
  }

  function mount(target, code, opts) {
    opts = opts || {};
    var card = document.createElement("div");
    card.className = "sculta-card";
    var head = document.createElement("div");
    head.className = "sculta-head";
    head.innerHTML = '<span>SCULTA // HOLOGRAM</span><span class="spacer"></span><button data-act="wire">WIREFRAME</button>';
    var view = document.createElement("div");
    view.className = "sculta-view";
    var foot = document.createElement("div");
    foot.className = "sculta-foot";
    foot.innerHTML = '<button data-act="stl">EXPORT .STL</button><button data-act="glb">EXPORT .GLB</button><span class="hint" style="margin-left:auto;align-self:center">DRAG · ROTATE · PINCH · ZOOM</span>';
    var pre = document.createElement("pre");
    pre.className = "sculta-code";
    pre.textContent = code;
    card.appendChild(head);
    card.appendChild(view);
    card.appendChild(foot);
    card.appendChild(pre);
    target.appendChild(card);

    var state = { wire: false, root: null, renderer: null, scene: null, camera: null, controls: null, raf: 0, disposed: false };

    function init() {
      var w = view.clientWidth || 320, h = view.clientHeight || 240;
      state.scene = new V.Scene();
      state.camera = new V.PerspectiveCamera(38, w / h, 0.1, 20000);
      state.renderer = new V.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
      state.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      state.renderer.setSize(w, h, false);
      state.renderer.setClearColor(0x000000, 0);
      view.appendChild(state.renderer.domElement);

      state.scene.add(new V.AmbientLight(0x8fd9ff, 0.7));
      var key = new V.DirectionalLight(0xffffff, 1.0); key.position.set(80, 120, 100); state.scene.add(key);
      var rim = new V.DirectionalLight(0x987BFF, 0.8); rim.position.set(-120, -60, -100); state.scene.add(rim);

      try { state.root = build(code); } catch (e) {
        view.innerHTML = '<p style="padding:16px;color:#FF8C80;font-family:var(--mono);font-size:11px">' + (e.message || e) + "</p>";
        return;
      }
      // Re-centre the model at the origin for a stable orbit.
      var box = new V.Box3().setFromObject(state.root);
      var center = box.getCenter(new V.Vector3());
      var size = box.getSize(new V.Vector3());
      state.root.position.sub(center);
      state.scene.add(state.root);

      var maxDim = Math.max(size.x, size.y, size.z, 1);
      state.camera.position.set(maxDim * 1.1, maxDim * 0.85, maxDim * 1.35);
      state.camera.near = maxDim / 100;
      state.camera.far = maxDim * 60;
      state.camera.updateProjectionMatrix();

      var controls = new V.OrbitControls(state.camera, state.renderer.domElement);
      controls.target.set(0, 0, 0);
      controls.enableDamping = true;
      controls.dampingFactor = 0.08;
      controls.enablePan = false;
      controls.enableZoom = true;
      controls.rotateSpeed = 0.9;
      controls.zoomSpeed = 0.8;
      controls.autoRotate = true;
      controls.autoRotateSpeed = 1.1;
      controls.update();
      state.controls = controls;
    }

    function loop() {
      if (state.disposed) return;
      state.raf = requestAnimationFrame(loop);
      if (state.controls) state.controls.update();
      if (state.renderer && state.scene && state.camera) {
        state.renderer.render(state.scene, state.camera);
      }
    }

    function resize() {
      if (!state.renderer) return;
      var w = view.clientWidth || 320, h = view.clientHeight || 240;
      state.camera.aspect = w / h;
      state.camera.updateProjectionMatrix();
      state.renderer.setSize(w, h, false);
    }

    function setWire(on) {
      state.wire = on;
      if (!state.root) return;
      state.root.traverse(function (m) {
        if (m.isMesh && m.material && !m.userData.cutter) {
          m.material.wireframe = on;
          m.material.needsUpdate = true;
        }
      });
    }

    function hideCutters(hide) {
      if (!state.root) return;
      state.root.traverse(function (m) { if (m.userData && m.userData.cutter) m.visible = !hide; });
    }

    card.addEventListener("click", function (ev) {
      var btn = ev.target.closest ? ev.target.closest("button[data-act]") : null;
      if (!btn) return;
      var act = btn.getAttribute("data-act");
      if (act === "wire") {
        setWire(!state.wire);
        btn.textContent = state.wire ? "METALLIC" : "WIREFRAME";
      } else if (act === "stl") {
        if (!state.root || !V.STLExporter) return;
        hideCutters(true);
        var data = new V.STLExporter().parse(state.root);
        hideCutters(false);
        download("kyros-sculta.stl", new Blob([data], { type: "model/stl" }));
      } else if (act === "glb") {
        if (!state.root || !V.GLTFExporter) return;
        hideCutters(true);
        new V.GLTFExporter().parse(state.root, function (gltf) {
          hideCutters(false);
          download("kyros-sculta.glb", new Blob([gltf], { type: "model/gltf-binary" }));
        }, { binary: true });
      }
    });

    init();
    if (state.root) {
      loop();
      if (window.ResizeObserver) {
        var ro = new ResizeObserver(resize);
        ro.observe(view);
      } else {
        window.addEventListener("resize", resize);
      }
      document.addEventListener("kyros:view-hidden", function () { state.disposed = true; cancelAnimationFrame(state.raf); });
    }
    return card;
  }

  var DEMO = [
    "body   = box(80, 40, 8)",
    "boss   = cyl(10, 26)",
    "post   = translate(boss, [0, 0, 20])",
    "model  = union(body, post)"
  ].join("\n");

  window.KyrosSculta = {
    available: true,
    parse: parse,
    build: build,
    mount: mount,
    demo: function () { return DEMO; }
  };
})();
