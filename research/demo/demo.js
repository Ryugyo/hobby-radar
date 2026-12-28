"use strict";
const $ = id => document.getElementById(id);
const icon = name => '<svg aria-hidden="true"><use href="#' + name + '"/></svg>';
const safe = value => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const price = value => value == null ? "—" : "¥" + value.toLocaleString("zh-CN");
const labels = {all:"全部", match:"已达标", over:"超预算", review:"待核实", excluded:"已排除"};
const grades = {unknown:"未说明", used:"二手", new:"全新"};
let input, result, models, busy = false, filter = "all";

async function request(url, body) {
  const response = await fetch(url, body && {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请检查输入后重试");
  return data;
}

function report(error) {
  const message = error instanceof TypeError ? "无法连接本地演示服务，请确认程序仍在运行。" : error.message;
  if ($("panel").open) {
    let note = $("content").querySelector("[role=alert]");
    if (!note) {
      note = document.createElement("p");
      note.role = "alert";
      $("content").prepend(note);
    }
    note.textContent = message;
  } else {
    $("error").textContent = message;
    $("error").hidden = false;
  }
}

async function play(next) {
  if (busy) return;
  busy = true;
  try {
    result = await request("/api/replay", next);
    input = next;
    filter = "all";
    $("panel").close();
    $("error").hidden = true;
    render();
  } catch (error) {
    report(error);
  } finally { busy = false; }
}
function start(model) {
  return play({code:model.code, new:model.new, used:model.used, actions:[]});
}
function step(action) {
  if (!input) return;
  if (!$("apply").disabled) {
    report(new Error("请先应用已修改的预算，或改回原值。"));
    return;
  }
  return play({...input, actions:[...input.actions, action]});
}

function render() {
  const model = models.find(m => m.code === input.code);
  const {stage, stages, history, inbox, editable, lastSuccess} = result;
  const current = history.at(-1);
  const failed = current.state === "failed";
  $("modelName").textContent = model.name;
  $("modelCode").textContent = model.code;
  $("modelNote").textContent = model.kind === "套装" ? "机体 + 推进器 · 整套出售" : "标准机体 · 不含推进器";
  $("limitNew").value = input.new;
  $("limitUsed").value = input.used;
  $("apply").disabled = true;
  $("count").textContent = inbox.length;
  $("count").classList.toggle("on", !!inbox.length);
  $("stages").innerHTML = stages.map((name, i) =>
    `<li class="${i < stage ? "done" : i === stage ? "active" : ""}" ${i === stage ? 'aria-current="step"' : ""}>
     <b>${i < stage ? icon("check") : i+1}</b>${name}</li>`).join("");
  $("next").querySelector("span").textContent = stage === stages.length-1 ? "从头复演" : "下一轮";
  $("edit").disabled = editable === null;
  $("state").textContent = `第 ${current.seq} 轮 · ${failed ? "失败" : current.posts+" 条挂牌"}`;
  const notice = $("notice");
  notice.classList.toggle("warn", failed);
  notice.hidden = false;
  if (failed) {
    notice.textContent = `模拟来源超时，本轮检查失败。最近成功在第 ${lastSuccess} 轮，历史保留。`;
  } else if (!current.posts) {
    notice.textContent = "本轮查询成功，未返回挂牌。旧帖状态未知，继续保留历史。";
  } else if (current.added) {
    notice.innerHTML = icon("check") + `新增 ${current.added} 条达标提醒，已记入站内。<button class="plain push" id="showInbox">查看提醒 →</button>`;
    $("showInbox").onclick = showInbox;
  } else if (current.seq > 1) {
    notice.textContent = current.hits ? "已有达标报价仍符合条件，本轮没有重复提醒。" : "本轮未确认新的达标报价。";
  } else notice.hidden = true;
  $("foot").textContent = failed ? "未取得新数据，未用旧价补入本轮。" :
    `各入口共返回 ${current.units} 条 · 去重后 ${current.posts} 条挂牌 · 点击报价查看原文和判断依据`;
  renderRows();
}

function renderRows() {
  const {rows, latest, history} = result;
  const visible = rows.filter(row => filter === "all" || row.status === filter);
  $("filters").innerHTML = Object.entries(labels).map(([key,label]) =>
    `<button data-key="${key}" aria-pressed="${key === filter}">${label}<b>${key === "all" ? rows.length : rows.filter(r => r.status === key).length}</b></button>`).join("");
  const area = $("listing");
  if (!rows.length) {
    const message = history.at(-1).state === "failed" ? "检查失败，当前报价未知" : "本轮没有命中";
    area.innerHTML = `<div class="empty"><h3>${message}</h3><p>本轮没有可比较的价格，不能据此判断售出或下架。</p></div>
      <div class="past"><h4>历史参考 · 不计入本轮</h4>${latest.map(r =>
        `<div class="logrow"><b>${r.post}　${price(r.price)}</b><small>第 ${r.seq} 轮 · ${safe(r.line)}</small></div>`).join("") || "<p>暂无历史价格</p>"}</div>`;
    return;
  }
  if (!visible.length) {
    area.innerHTML = '<p class="empty">本轮没有此类报价</p>';
    return;
  }
  area.innerHTML = '<div class="columns"><span>交易对象 / 挂牌</span><span>成色</span><span>商品价</span><span>判断依据</span></div>' +
    visible.map(r => {
      const prior = r.previous != null && r.price != null && r.previous !== r.price;
      const verdict = r.status === "match" ? (r.alert ? "首次或重新达标，已记录提醒" : "持续达标，没有重复提醒") :
        {over:"超出预算，保留复查", review:"证据不足，暂不提醒", excluded:"不参与当前款式比价"}[r.status];
      return `<details class="${r.alert ? "hit" : ""}"><summary>
       <span class="title">${r.name}<small>${r.post} · ${r.paths.join(" / ")}</small></span>
       <span class="grade">${grades[r.grade]}</span>
       <span class="money">${price(r.price)}${prior ? '<small><s>'+price(r.previous)+'</s></small>' : ""}</span>
       <span class="decision"><span class="tag ${r.status}">${labels[r.status]}</span><small>${r.reason}</small></span>
       ${icon("more")}</summary><div class="evidence">
       <p>模拟原帖 ${r.post} · ${r.paths.join("、")}</p>
       <blockquote>${safe(result.originals[r.post])}</blockquote>
       <p>本项原文　${safe(r.line)}</p>
       ${r.previousLine ? '<p>上次报价　第 '+r.previousSeq+' 轮 · '+safe(r.previousLine)+'</p>' : ""}
       ${r.model ? '<p>比对依据　挂牌 '+r.post+' · 款式 '+r.model+'，忽略行序与价格</p>' : ""}
       <b>${verdict}</b>${r.previous != null ? ' · 上次已知价 '+price(r.previous) : ""}
       ${r.post === "A01" ? '<button class="link plain" data-edit>修改这条混售帖 →</button>' : ""}
       </div></details>`;
    }).join("");
}

function openPanel(title, html) {
  $("heading").textContent = title;
  $("content").innerHTML = html;
  $("panel").showModal();
}
function showInbox() {
  if (!result) return;
  openPanel("站内提醒", result.inbox.slice().reverse().map(r =>
    `<div class="logrow"><b>第 ${r.seq} 轮 · ${r.name}　<span class="gain">${price(r.price)}</span></b>
     <small>${r.post} · ${r.paths.join(" / ")} · ${grades[r.grade]} · ${r.reason}</small>
     <p>${safe(r.line)}</p></div>`).join("") || '<p class="empty">暂无提醒。首次确认达标时将在这里保留记录。</p>');
}
function showEditor() {
  if (!result || !result.editable) return;
  openPanel("编辑模拟混售帖 · A01", $("editor").innerHTML);
  $("text").value = result.editable;
  $("restore").onclick = () => $("text").value = result.editable;
  $("editPost").onsubmit = e => {
    e.preventDefault();
    step({text:$("text").value});
  };
}
$("choose").onclick = () => {
  if (!models) return;
  openPanel("选择监控款式", '<p>本地合成目录 · 选择后使用该款示例预算从第一轮开始。</p><input type="search" id="query" aria-label="查找款式" placeholder="输入星舟、套装、机体或型号" maxlength="80"><div id="options"></div>');
  const field = $("query");
  field.focus();
  field.oninput = async () => {
    const q = field.value.trim();
    try {
      const options = q ? await request("/api/catalog?q="+encodeURIComponent(q)) : models;
      if ($("query") !== field || field.value.trim() !== q) return;
      $("options").innerHTML = options.map(m =>
        `<button data-model="${m.code}" class="option ${m.code===input.code?"active":""}"><span>${m.name}<small>${m.code} · ${m.kind}</small></span>${icon(m.code===input.code?"check":"more")}</button>`).join("") || "<p>合成目录中未找到，请换用款式名。</p>";
      $("options").querySelectorAll("button").forEach(b => b.onclick = () =>
        b.dataset.model === input.code ? $("panel").close() : start(models.find(m=>m.code===b.dataset.model)));
    } catch (error) { report(error); }
  };
  field.oninput();
};
$("guide").onclick = () => openPanel("怎样体验离线演示", $("instructions").innerHTML);
$("dismiss").onclick = () => $("panel").close();
$("alerts").onclick = showInbox;
$("log").onclick = () => result && openPanel("检查记录", result.history.slice().reverse().map(r =>
  `<div class="logrow"><b>第 ${r.seq} 轮　${r.title}</b><small>${r.state==="failed" ? "失败 · 来源超时" :
    `成功 · ${r.posts} 条挂牌 · ${r.hits} 项达标`} · 新增 ${r.added} 条提醒</small></div>`).join(""));
$("edit").onclick = showEditor;
$("listing").onclick = e => { if (e.target.closest("[data-edit]")) showEditor(); };
$("filters").onclick = e => {
  const button = e.target.closest("button");
  if (button) { filter = button.dataset.key; renderRows(); }
};
$("budget").oninput = () => $("apply").disabled =
  $("limitNew").valueAsNumber === input.new && $("limitUsed").valueAsNumber === input.used;
$("budget").onsubmit = e => {
  e.preventDefault();
  play({...input, new:$("limitNew").valueAsNumber, used:$("limitUsed").valueAsNumber, actions:[]});
};
$("next").onclick = () => result && (result.stage === result.stages.length-1 ?
  play({...input, actions:[]}) : step("next"));
$("repeat").onclick = () => step("repeat");
$("resetDemo").onclick = () => models && start(models[0]);
request("/api/catalog").then(data => { models=data; return start(data[0]); }).catch(report);
