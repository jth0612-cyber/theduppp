// 내 시간표: 빈 칸을 누르면 그 요일·시간으로 추가, 칸을 누르면 아래에서 시트가 올라와 내용을 보여 주고 고치기·지우기
(function () {
  "use strict";
  var grid = document.querySelector("[data-tt]"), sheet = document.querySelector("[data-tt-sheet]");
  if (!grid || !sheet) return;
  var form = sheet.querySelector("[data-tt-form]"), title = sheet.querySelector("[data-tt-title]");
  var del = sheet.querySelector("[data-tt-del]"), save = sheet.querySelector("[data-tt-save]");
  var days = Array.prototype.slice.call(form.querySelectorAll('input[name="weekday"]'));
  var tones = Array.prototype.slice.call(form.querySelectorAll('input[name="tone"]'));
  var first = parseInt(grid.dataset.first, 10) || 9, rows = parseInt(grid.dataset.rows, 10) || 78;
  var editing = false, lastFocus = null, editId = "";
  var errEl = form.querySelector("[data-tt-err]");
  function say(msg) { if (errEl) { errEl.textContent = msg || ""; errEl.hidden = !msg; } }
  var pad = function (n) { return (n < 10 ? "0" : "") + n; };
  var hm = function (m) { m = Math.max(7 * 60, Math.min(23 * 60 + 55, m)); return pad(Math.floor(m / 60)) + ":" + pad(m % 60); };

  function open(opts) {
    editing = !!opts.id; lastFocus = document.activeElement;
    form.action = editing ? form.dataset.edit.replace(/\/0$/, "/" + opts.id) : form.dataset.new;
    title.textContent = editing ? "일정 수정" : "일정 추가";
    save.textContent = editing ? "저장" : "추가하기";
    del.hidden = !editing;
    form.elements.title.value = opts.title || "";
    form.elements.room.value = opts.room || "";
    form.elements.starts.value = opts.starts || "09:00";
    form.elements.ends.value = opts.ends || "10:00";
    days.forEach(function (d) { d.checked = opts.days.indexOf(parseInt(d.value, 10)) >= 0; });
    tones.forEach(function (t) { t.checked = opts.tone !== undefined && String(opts.tone) === t.value; });
    editId = opts.id || ""; say("");
    sheet.hidden = false; document.body.classList.add("tt-open");
    setTimeout(function () { form.elements.title.focus(); }, 30);
  }
  function close() { sheet.hidden = true; document.body.classList.remove("tt-open"); if (lastFocus) lastFocus.focus(); }

  // 칸을 눌렀을 때: 내용을 먼저 보여 주는 시트. '고치기'를 눌러야 입력 화면이 열린다.
  var WD = ["월", "화", "수", "목", "금", "토", "일"];
  function info(opts) {
    var d = document.createElement("dialog"); d.className = "sheet-dlg tt-info";
    var box = document.createElement("div"); box.className = "sd-box";
    var p = document.createElement("p"); p.textContent = opts.title;
    var subEl = document.createElement("span"); subEl.className = "sd-sub";
    [WD[opts.days[0]] + " " + opts.starts + "–" + opts.ends, opts.room].filter(Boolean).forEach(function (t, i) {
      if (i) { var s = document.createElement("span"); s.className = "sep"; s.setAttribute("aria-hidden", "true"); subEl.appendChild(s); }
      subEl.appendChild(document.createTextNode(t));
    });
    var act = document.createElement("div"); act.className = "sd-act sd-act-3";
    [["닫기", "btn", "close"], ["삭제", "btn danger", "del"], ["수정", "btn primary", "edit"]].forEach(function (b) {
      var x = document.createElement("button"); x.type = "button"; x.className = b[1]; x.value = b[2]; x.textContent = b[0]; act.appendChild(x);
    });
    box.appendChild(p); box.appendChild(subEl); box.appendChild(act); d.appendChild(box); document.body.appendChild(d);
    var shut = function () { d.close(); d.remove(); };
    d.addEventListener("click", function (e) {
      var b = e.target.closest("button");
      if (!b) { if (e.target === d) shut(); return; }
      shut();
      if (b.value === "edit") open(opts);
      if (b.value === "del") {          // 지우기는 확인 창을 거친다 (지우기 버튼의 data-confirm). 어느 칸인지 창에 적는다
        del.setAttribute("data-confirm", WD[opts.days[0]] + "요일 " + opts.starts + " " + opts.title + " 일정을 삭제할까요?");
        form.action = form.dataset.edit.replace(/\/0$/, "/" + opts.id);
        if (form.requestSubmit) form.requestSubmit(del); else open(opts);
      }
    });
    d.addEventListener("cancel", function () { d.remove(); });
    d.showModal();
  }

  document.querySelector("[data-tt-new]").addEventListener("click", function () {
    open({ days: [] });
  });
  grid.addEventListener("click", function (e) {
    var b = e.target.closest("[data-tt-edit]");
    if (b) {
      return info({ id: b.dataset.ttEdit, days: [parseInt(b.dataset.day, 10)], starts: b.dataset.starts, ends: b.dataset.ends,
                    title: b.dataset.title, room: b.dataset.room, tone: b.dataset.tone });
    }
    var col = e.target.closest("[data-tt-day]");
    if (col) {
      // 누른 높이로 시간을 정한다 (30분 단위), 기본 1시간짜리
      var r = col.getBoundingClientRect(), k = Math.max(0, Math.min(0.999, (e.clientY - r.top) / r.height));
      var m = first * 60 + Math.floor(k * rows * 10 / 30) * 30;
      open({ days: [parseInt(col.dataset.ttDay, 10)], starts: hm(m), ends: hm(m + 60) });
    }
  });
  // 고칠 때는 요일 하나만
  days.forEach(function (d) {
    d.addEventListener("change", function () { if (editing && d.checked) days.forEach(function (o) { if (o !== d) o.checked = false; }); });
  });
  form.elements.starts.addEventListener("change", function () {
    var s = form.elements.starts.value, e = form.elements.ends.value;
    if (s && (!e || e <= s)) { var m = parseInt(s.slice(0, 2), 10) * 60 + parseInt(s.slice(3), 10) + 60; form.elements.ends.value = hm(m); }
  });
  form.addEventListener("submit", function (e) {
    var isDel = e.submitter && e.submitter.hasAttribute("data-tt-del");
    if (isDel) return;
    // 틀린 곳이 있으면 폼을 닫지 않고 그 자리에서 알린다 (적은 값이 남는다)
    var t = form.elements.title, s = form.elements.starts.value, en = form.elements.ends.value, msg = "", at = null;
    var picked = days.filter(function (d) { return d.checked; }).map(function (d) { return parseInt(d.value, 10); });
    if (!t.value.trim()) { msg = "이름을 입력해 주세요."; at = t; }
    else if (!picked.length) { msg = "요일을 선택해 주세요."; at = days[0]; }
    else if (!s || !en) { msg = "시작과 끝 시간을 선택해 주세요."; at = s ? form.elements.ends : form.elements.starts; }
    else if (en <= s) { msg = "끝나는 시간이 시작보다 뒤여야 해요."; at = form.elements.ends; }
    else {
      [].some.call(grid.querySelectorAll("[data-tt-edit]"), function (b) {
        var d = parseInt(b.dataset.day, 10);
        if (b.dataset.ttEdit === String(editId) || picked.indexOf(d) < 0) return false;
        if (b.dataset.starts < en && s < b.dataset.ends) { msg = WD[d] + "요일 " + b.dataset.starts + "~" + b.dataset.ends + " '" + b.dataset.title + "'과 겹쳐요."; at = form.elements.starts; return true; }
        return false;
      });
    }
    say(msg);
    if (msg) { e.preventDefault(); e.stopImmediatePropagation(); if (at) at.focus(); }
  });
  sheet.addEventListener("click", function (e) { if (e.target === sheet || e.target.closest("[data-tt-close]")) close(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !sheet.hidden) close(); });
})();
