"use strict";

const canvas = document.querySelector("#cloud");
const statusLabel = document.querySelector("#status");
const notice = document.querySelector("#notice");
const stats = document.querySelector("#stats");
const topic = document.querySelector("#topic");
const reset = document.querySelector("#reset");

const statuses = {
  waiting: ["等待点云", "尚未收到机械狗点云，请检查有线连接和 DDS 发现地址"],
  live: ["实时接收", ""],
  stale: ["点云已中断", "已超过 2 秒未收到新帧"],
  offline: ["网页服务失联", "正在重连本地服务"],
  error: ["浏览器无法绘制", "请启用 WebGL 后刷新"],
};

function showStatus(state) {
  const [label, detail] = statuses[state];
  if (statusLabel.dataset.state !== state) statusLabel.textContent = label;
  statusLabel.dataset.state = state;
  notice.textContent = detail;
  notice.hidden = !detail;
}

function start() {
  const gl = canvas.getContext("webgl", { alpha: false });
  if (!gl) {
    showStatus("error");
    document.querySelectorAll("header button").forEach(button => { button.disabled = true; });
    return;
  }

  const program = gl.createProgram();
  function addShader(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  addShader(gl.VERTEX_SHADER, `
    attribute vec3 position;
    uniform vec3 right, up, toward;
    uniform float distance, aspect, pixelScale;
    uniform vec4 color;
    varying vec3 tint;
    void main() {
      float depth = distance - dot(toward, position);
      gl_Position = vec4(1.6 * dot(right, position) / aspect,
                         1.6 * dot(up, position), depth - 0.15, depth);
      gl_PointSize = pixelScale;
      tint = color.a > 0.0 ? color.rgb :
        mix(vec3(0.31, 0.70, 0.92), vec3(1.0, 0.82, 0.54),
            smoothstep(-0.25, 2.5, position.z));
    }
  `);
  addShader(gl.FRAGMENT_SHADER, `
    precision mediump float;
    varying vec3 tint;
    void main() { gl_FragColor = vec4(tint, 1.0); }
  `);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  const position = gl.getAttribLocation(program, "position");
  gl.enableVertexAttribArray(position);
  const uniforms = Object.fromEntries(
    ["right", "up", "toward", "distance", "aspect", "pixelScale", "color"]
      .map(name => [name, gl.getUniformLocation(program, name)]),
  );

  const grid = [];
  for (let n = -10; n <= 10; n++) grid.push(n, -10, 0, n, 10, 0, -10, n, 0, 10, n, 0);
  const gridSize = grid.length / 3;
  grid.push(0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 2);
  const guideBuffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, guideBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(grid), gl.STATIC_DRAW);
  const pointBuffer = gl.createBuffer();
  let yaw = 0.78;
  let pitch = 0.55;
  let distance = 12;
  let pointCount = 0;
  let drawing = false;

  function draw() {
    drawing = false;
    const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.round(canvas.clientWidth * pixelRatio));
    const height = Math.max(1, Math.round(canvas.clientHeight * pixelRatio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    gl.clearColor(0.07, 0.105, 0.17, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const cy = Math.cos(yaw), sy = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    gl.uniform3f(uniforms.right, -sy, cy, 0);
    gl.uniform3f(uniforms.up, -cy * sp, -sy * sp, cp);
    gl.uniform3f(uniforms.toward, cy * cp, sy * cp, sp);
    gl.uniform1f(uniforms.distance, distance);
    gl.uniform1f(uniforms.aspect, width / height);
    gl.uniform1f(uniforms.pixelScale, 2 * pixelRatio);
    gl.bindBuffer(gl.ARRAY_BUFFER, guideBuffer);
    gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 0, 0);
    const axes = [[0.95, 0.41, 0.43], [0.36, 0.86, 0.56], [0.35, 0.67, 1]];
    axes.forEach(([r, g, b], i) => {
      gl.uniform4f(uniforms.color, r, g, b, 1);
      gl.drawArrays(gl.LINES, gridSize + 2 * i, 2);
    });
    gl.uniform4f(uniforms.color, 0.17, 0.23, 0.33, 1);
    gl.drawArrays(gl.LINES, 0, gridSize);

    if (pointCount) {
      gl.bindBuffer(gl.ARRAY_BUFFER, pointBuffer);
      gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 0, 0);
      gl.uniform4f(uniforms.color, 0, 0, 0, 0);
      gl.drawArrays(gl.POINTS, 0, pointCount);
    }
  }

  function scheduleDraw() {
    if (!drawing) requestAnimationFrame(draw);
    drawing = true;
  }

  function orbit(dx, dy) {
    yaw -= dx * 0.008;
    pitch = Math.max(-1.52, Math.min(1.52, pitch + dy * 0.008));
    scheduleDraw();
  }

  function zoom(delta) {
    distance = Math.max(0.6, Math.min(160, distance * Math.exp(delta * 0.0015)));
    scheduleDraw();
  }

  let pointer;
  canvas.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    pointer = {id: event.pointerId, x: event.clientX, y: event.clientY};
    canvas.setPointerCapture(pointer.id);
  });
  canvas.addEventListener("pointermove", event => {
    if (event.pointerId !== pointer?.id) return;
    orbit(event.clientX - pointer.x, event.clientY - pointer.y);
    pointer.x = event.clientX;
    pointer.y = event.clientY;
  });
  canvas.addEventListener("lostpointercapture", () => { pointer = undefined; });
  canvas.addEventListener("wheel", event => {
    event.preventDefault();
    zoom(event.deltaY * (event.deltaMode === 1 ? 20 : 1));
  }, { passive: false });
  canvas.addEventListener("keydown", event => {
    const actions = {
      ArrowLeft: () => orbit(-30, 0), ArrowRight: () => orbit(30, 0),
      ArrowUp: () => orbit(0, -30), ArrowDown: () => orbit(0, 30),
      "+": () => zoom(-100), "=": () => zoom(-100), "-": () => zoom(100),
    };
    if (!Object.hasOwn(actions, event.key)) return;
    event.preventDefault();
    actions[event.key]();
  });
  document.querySelector("#top").addEventListener("click", () => {
    yaw = -Math.PI / 2;
    pitch = Math.PI / 2;
    scheduleDraw();
  });
  document.querySelector("#side").addEventListener("click", () => {
    yaw = -Math.PI / 2;
    pitch = 0;
    scheduleDraw();
  });
  reset.addEventListener("click", () => {
    yaw = 0.78;
    pitch = 0.55;
    distance = 12;
    scheduleDraw();
  });
  new ResizeObserver(scheduleDraw).observe(canvas);

  let tag;
  async function poll() {
    try {
      const response = await fetch("/cloud", {
        cache: "no-store",
        headers: tag ? { "If-None-Match": tag } : {},
        signal: AbortSignal.timeout(2500),
      });
      if (!response.ok && response.status !== 304) throw Error(response.status);
      topic.textContent = decodeURIComponent(response.headers.get("X-Cloud-Topic") || "");
      const state = response.headers.get("X-Cloud-State");
      if (response.status === 200) {
        const points = new Float32Array(await response.arrayBuffer());
        if (points.length % 3 !== 0) throw Error("点云帧长度错误");
        pointCount = points.length / 3;
        gl.bindBuffer(gl.ARRAY_BUFFER, pointBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, points, gl.DYNAMIC_DRAW);
        const sequence = response.headers.get("X-Cloud-Sequence");
        const frame = decodeURIComponent(response.headers.get("X-Cloud-Frame") || "");
        stats.textContent = [frame, `${pointCount.toLocaleString()} 点`, `第 ${sequence} 帧`].filter(Boolean).join(" ／ ");
        tag = response.headers.get("ETag");
        scheduleDraw();
      } else if (response.status === 204) {
        tag = undefined;
        stats.textContent = "";
        if (pointCount) {
          pointCount = 0;
          scheduleDraw();
        }
      }
      if (state) showStatus(state);
      if (topic.textContent === "demo/cloud") {
        statusLabel.textContent = "模拟点云";
        return;
      }
    } catch {
      tag = undefined;
      pointCount = 0;
      stats.textContent = "";
      scheduleDraw();
      showStatus("offline");
    } finally {
      if (topic.textContent !== "demo/cloud") setTimeout(poll, 75);
    }
  }
  showStatus("waiting");
  poll();
}

const robotStatus = document.querySelector("#robot-state-status");
const robotFields = Object.fromEntries(
  ["stamp", "rpy", "position", "gyro", "accel"].map(key => [key, document.querySelector(`#robot-${key}`)])
);
const robotStatusText = {
  waiting: "等待状态数据",
  live: "接收中",
  stale: "状态数据已中断",
  offline: "状态接口不可用",
};

function formatStateVector(values, scale = 1) {
  return values?.map(value => Number.isFinite(value) ? (value * scale).toFixed(2) : "—").join(" / ") ?? "—";
}

async function pollRobotState() {
  let sample;
  try {
    const response = await fetch("/robot-state", {
      cache: "no-store",
      signal: AbortSignal.timeout(2500),
    });
    if (!response.ok) throw Error(response.status);
    sample = await response.json();
  } catch {
    sample = { status: "offline" };
  }
  const label = robotStatusText[sample.status] ?? robotStatusText.offline;
  if (robotStatus.textContent !== label) robotStatus.textContent = label;
  robotStatus.dataset.state = sample.status;
  document.querySelector("#source").textContent = sample.topic ?? "";
  const values = sample.status === "live" ? {
    stamp: sample.stamp?.sec || sample.stamp?.nanosec
      ? `${sample.stamp.sec} s + ${sample.stamp.nanosec} ns` : "未提供有效时间",
    rpy: formatStateVector(sample.imu_state?.rpy, 180 / Math.PI),
    position: formatStateVector(sample.position),
    gyro: formatStateVector(sample.imu_state?.gyroscope),
    accel: formatStateVector(sample.imu_state?.accelerometer),
  } : {};
  for (const [name, element] of Object.entries(robotFields)) {
    element.textContent = values[name] ?? "—";
  }
  if (sample.topic === "demo/state") {
    robotStatus.textContent = "模拟状态";
    return;
  }
  setTimeout(pollRobotState, 250);
}

pollRobotState();

try {
  start();
} catch (error) {
  console.error(error);
  showStatus("error");
  document.querySelectorAll("header button").forEach(button => { button.disabled = true; });
}
