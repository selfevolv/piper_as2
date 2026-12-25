// Embedded in the offline trimesh viewer after the glTF scene loads.
{
  const systems = /*TREE*/{};
  const panel = document.createElement("details");
  panel.open = true;
  panel.id = "assembly";
  panel.innerHTML = `
    <style>
      #assembly { position:fixed; top:16px; left:16px; width:218px; color:#202a33;
        font:14px/1.5 system-ui,sans-serif; background:#f6f8faef; border:1px solid #dfe4e8;
        box-shadow:0 4px 18px #17242f12; border-radius:12px; max-height:calc(100vh - 32px); overflow:auto }
      #assembly summary { cursor:pointer; padding:7px 14px; font-weight:550 }
      #assembly>summary { padding:12px 14px }
      #assembly details { border-top:1px solid #e1e6ea }
      #assembly label { display:block; cursor:pointer; padding:4px 12px 4px 30px; font-size:13px }
      #assembly input { vertical-align:middle; margin:0 8px 2px 0; accent-color:#176dcc }
      #assembly .pending { color:#64717e; cursor:default }
      #assembly button { border:0; background:none; color:#1264b5; font:inherit; cursor:pointer; padding:9px 14px }
      #assembly summary:hover, #assembly label:not(.pending):hover { background:#e6edf4 }
    </style>
    <summary>AS2 移动作业机器人</summary>`;
  const controls = [];
  function refresh() {
    for (const {input, meshes} of controls) {
      input.checked = meshes.every(mesh => mesh.visible);
      input.indeterminate = !input.checked && meshes.some(mesh => mesh.visible);
    }
    render();
  }
  function row(parent, text, names) {
    const heading = parent.tagName === "SUMMARY";
    const label = document.createElement(heading ? "span" : "label");
    parent.append(label);
    if (names.length) {
      const meshes = names.map(name => gltf.scene.getObjectByName(name));
      const input = document.createElement("input");
      input.type = "checkbox";
      input.setAttribute("aria-label", text);
      input.checked = true;
      input.onchange = () => {
        for (const mesh of meshes) mesh.visible = input.checked;
        refresh();
      };
      controls.push({input, meshes});
      label.append(input);
    } else {
      label.className = "pending";
    }
    label.append(text);
  }
  for (const [system, parts] of Object.entries(systems)) {
    const group = document.createElement("details");
    const summary = document.createElement("summary");
    row(summary, system, Object.values(parts).flat());
    group.append(summary);
    for (const [part, names] of Object.entries(parts)) row(group, part, names);
    panel.append(group);
  }
  const reset = document.createElement("button");
  reset.textContent = "全部显示";
  reset.onclick = () => {
    for (const {meshes} of controls) for (const mesh of meshes) mesh.visible = true;
    refresh();
  };
  panel.append(reset);
  document.body.append(panel);
}
