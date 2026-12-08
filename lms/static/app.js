// CSP 때문에 인라인 스크립트 대신 이 파일만 사용한다.
// 사진 칸(.drop): 고른 장수를 칸 안 제목에 보여 준다
document.addEventListener("change", function (e) {
  var inp = e.target;
  if (!inp.classList || !inp.classList.contains("drop-input")) return;
  var b = inp.parentNode.querySelector('label.drop[for="' + inp.id + '"] b');
  if (!b) return;
  if (!b.hasAttribute("data-base")) b.setAttribute("data-base", b.textContent);
  var n = inp.files ? inp.files.length : 0;
  if (inp.hasAttribute("data-photo-add")) return;            // 질문 폼은 아래에서 따로 쓴다 (이어 붙이기)
  b.textContent = n ? "사진 " + n + "장 (다시 누르면 변경)" : b.getAttribute("data-base");
});
// 확인 시트: window.confirm 대신 아래에서 올라오는 시트. ok() 는 '확인'을 눌렀을 때만 부른다.
function askSheet(msg, ok, danger, label) {
  var d = document.createElement("dialog");
  d.className = "sheet-dlg" + (danger ? " is-danger" : "");
  d.innerHTML = '<div class="sd-box"><p></p><div class="sd-act"><button type="button" class="btn" value="no">닫기</button><button type="button" class="btn primary" value="yes">확인</button></div></div>';
  if (label) d.querySelector("button[value=yes]").textContent = label;
  var cut = msg.search(/[?.]\s/);                      // 첫 문장은 제목, 나머지는 회색 설명 (토스 확인 시트)
  var p = d.querySelector("p");
  if (cut > 0 && cut < msg.length - 2) {
    p.textContent = msg.slice(0, cut + 1);
    var sub = document.createElement("span"); sub.className = "sd-sub"; sub.textContent = msg.slice(cut + 1).trim();
    p.insertAdjacentElement("afterend", sub);
  } else p.textContent = msg;
  document.body.appendChild(d);
  var close = function () { d.close(); d.remove(); };
  d.addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (b) { close(); if (b.value === "yes") ok(); }
    else if (e.target === d) close();
  });
  d.addEventListener("cancel", function (e) { e.preventDefault(); close(); });
  if (d.showModal) { d.showModal(); d.querySelector(".primary").focus(); }
  else { d.remove(); if (window.confirm(msg)) ok(); }
}
document.addEventListener("submit", function (e) {
  // 폼 또는 누른 버튼에 data-confirm 이 있으면 확인
  var f = e.target, sub = e.submitter;
  var msg = (sub && sub.getAttribute("data-confirm")) || f.getAttribute("data-confirm");
  if (!msg || f._confirmed) { f._confirmed = false; return; }
  e.preventDefault();
  e.stopImmediatePropagation();
  askSheet(msg, function () {
    f._confirmed = true;
    if (f.requestSubmit) f.requestSubmit(sub && sub.form === f ? sub : undefined); else f.submit();
  }, /삭제|초기화/.test(msg), (function (t) { return t && t.length <= 14 ? t : ""; })(sub ? sub.textContent.replace(/\s+/g, " ").trim() : ""));
}, true);

// 체크를 풀고 저장하면 큰일이 나는 칸(data-confirm-off): 처음에 체크돼 있다가 풀린 채로 저장할 때만 묻는다
document.querySelectorAll("input[type=checkbox][data-confirm-off]").forEach(function (c) {
  var was = c.checked, f = c.form;
  if (!f) return;
  f.addEventListener("submit", function (e) {
    if (!was || c.checked || f._off_ok) { f._off_ok = false; return; }
    e.preventDefault(); e.stopImmediatePropagation();
    askSheet(c.getAttribute("data-confirm-off"), function () { f._off_ok = true; f.requestSubmit ? f.requestSubmit() : f.submit(); }, true, c.getAttribute("data-confirm-label") || "");
  }, true);
});
// 공지의 교재 칸은 말머리가 '정오'일 때만
document.querySelectorAll("select[name=tag]").forEach(function (sel) {
  var f = sel.form && sel.form.querySelector("[name=textbook]"); if (!f) return;
  var box = f.closest(".field") || f, up = function () { box.hidden = sel.value !== "정오"; };
  sel.addEventListener("change", up); up();
});
// 날짜 두 칸(시작, 끝): 끝은 시작보다 이를 수 없다
document.querySelectorAll("input[data-min-for]").forEach(function (a) {
  var b = document.getElementById(a.getAttribute("data-min-for")); if (!b) return;
  a.addEventListener("change", function () { if (!a.value) return; b.min = a.value; if (!b.value || b.value < a.value) b.value = a.value; });
});
// 점수 입력표: Enter 로 다음 칸 이동
document.addEventListener("keydown", function (e) {
  if (e.key !== "Enter" || !e.target.classList.contains("score")) return;
  e.preventDefault();
  var inputs = Array.prototype.slice.call(document.querySelectorAll("input.score"));
  var next = inputs[inputs.indexOf(e.target) + 1];
  if (next) { next.focus(); next.select(); }
});

// ---------- 공용: 인쇄, 탭 ----------
document.addEventListener("click", function (e) {
  var p = e.target.closest("[data-print]");
  if (p) { window.print(); return; }
  var tab = e.target.closest("[data-tab]");
  if (tab) {
    document.querySelectorAll("[data-tab]").forEach(function (b) {
      var on = b === tab;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
      var panel = document.getElementById(b.getAttribute("data-tab"));
      if (panel) panel.hidden = !on;
    });
  }
});
document.addEventListener("DOMContentLoaded", function () {
  var first = document.querySelector("[data-tab].is-on");
  document.querySelectorAll("[data-tab]").forEach(function (b) {
    var panel = document.getElementById(b.getAttribute("data-tab"));
    if (panel && b !== first) panel.hidden = true;
  });
});

function csrfToken() {
  var m = document.querySelector('meta[name="csrf-token"]');
  return m ? m.getAttribute("content") : "";
}
function postForm(form) {
  return fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin",
    headers: { "X-Requested-With": "fetch" } }).then(function (r) { if (!r.ok) throw r; return r.json(); });
}

// ---------- 개념 카드: 뒤집기, 표시 후 다음 카드 ----------
document.addEventListener("click", function (e) {
  var flip = e.target.closest("[data-flip]");
  if (!flip) return;
  var front = flip.querySelector(".fc-front"), back = flip.querySelector(".fc-back");
  var showBack = back.hidden;
  back.hidden = !showBack; front.hidden = showBack;
  flip.classList.toggle("is-back", showBack);
});
document.addEventListener("submit", function (e) {
  var form = e.target;
  if (!form.matches("[data-mark]")) return;
  e.preventDefault();
  var card = form.closest("[data-card]");
  postForm(form).then(function () { nextCard(card); }).catch(function () { form.submit(); });
});
function nextCard(card) {
  var deck = card.closest("[data-deck]");
  var cards = Array.prototype.slice.call(deck.querySelectorAll("[data-card]"));
  var i = cards.indexOf(card);
  card.hidden = true;
  var next = cards[i + 1];
  if (next) {
    next.hidden = false;
    deck.querySelector("[data-pos]").textContent = i + 2;
    var f = next.querySelector("[data-flip]"); if (f) f.focus();
  } else {
    deck.querySelector("[data-done]").hidden = false;
  }
}

// ---------- 밝기(자동·밝게·어둡게) ----------
document.addEventListener("click", function (e) {
  var b = e.target.closest("[data-theme-toggle]");
  if (!b) return;
  var order = ["auto", "light", "dark"];
  var cur = "auto";
  try { cur = localStorage.getItem("theme") || "auto"; } catch (_) {}
  var next = order[(order.indexOf(cur) + 1) % 3];
  try { if (next === "auto") localStorage.removeItem("theme"); else localStorage.setItem("theme", next); } catch (_) {}
  if (next === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", next);
  themeLabel();
});
function themeLabel() {
  var cur = "auto";
  try { cur = localStorage.getItem("theme") || "auto"; } catch (_) {}
  document.querySelectorAll("[data-theme-toggle]").forEach(function (b) {
    b.textContent = { auto: "화면: 자동", light: "화면: 밝게", dark: "화면: 어둡게" }[cur];
  });
}
document.addEventListener("DOMContentLoaded", themeLabel);

// ---------- 앱 설치(서비스 워커)와 알림 ----------
// 앱(Capacitor) 안에서는 서비스 워커를 쓰지 않는다. 워커가 대신 보내는 요청에는 앱 표시(THeduApp)가 빠져서
// 서버가 앱인 줄 모르고, 앱 전용 스크립트(알림 등록, 방해 금지)를 내려 주지 않는다. 이미 등록된 워커도 지운다.
var IN_APP = /THeduApp\//.test(navigator.userAgent);
if ("serviceWorker" in navigator) {
  if (IN_APP) {
    navigator.serviceWorker.getRegistrations().then(function (rs) { rs.forEach(function (r) { r.unregister(); }); }).catch(function () {});
  } else {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {}); });
  }
}
function b64ToBytes(s) {
  var pad = "=".repeat((4 - (s.length % 4)) % 4);
  var raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  var out = new Uint8Array(raw.length);
  for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}
function pushSupported() {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}
function pushLabel() {
  var all = document.querySelectorAll("[data-push]");
  if (!all.length) return;
  if (IN_APP) { all.forEach(function (b) { b.style.display = "none"; }); return; }   // 앱은 기기 알림을 쓴다 (app_push.js)
  if (!pushSupported()) {
    all.forEach(function (b) { b.textContent = "알림은 홈 화면에 추가한 뒤 켤 수 있어요"; });
    return;
  }
  navigator.serviceWorker.ready.then(function (reg) { return reg.pushManager.getSubscription(); }).then(function (sub) {
    all.forEach(function (b) {
      b.textContent = sub ? "알림 켜짐" : (Notification.permission === "denied" ? "알림 차단됨" : "알림 켜기");
      b.setAttribute("aria-pressed", sub ? "true" : "false");
    });
  });
}
document.addEventListener("DOMContentLoaded", pushLabel);
document.addEventListener("click", function (e) {
  var b = e.target.closest("[data-push]");
  if (!b) return;
  if (!pushSupported()) {                      // 아이폰 사파리는 홈 화면에 추가한 앱에서만 알림이 된다
    b.textContent = /iPhone|iPad|iPod/.test(navigator.userAgent)
      ? "공유 버튼에서 '홈 화면에 추가'를 한 뒤, 추가된 앱에서 켜 주세요" : "이 브라우저에서는 알림을 켤 수 없어요";
    return;
  }
  navigator.serviceWorker.ready.then(function (reg) {
    return reg.pushManager.getSubscription().then(function (sub) {
      if (sub) {
        return fetch("/push/unsubscribe", { method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
          body: JSON.stringify({ endpoint: sub.endpoint }) }).then(function () { return sub.unsubscribe(); });
      }
      b.textContent = "권한 창에서 '허용'을 눌러 주세요";      // 권한 창이 늦게 뜨거나 안 떠도 지금 상태를 알 수 있게
      return Notification.requestPermission().then(function (perm) {
        if (perm !== "granted") throw new Error("denied");
        return fetch("/push/key", { credentials: "same-origin" }).then(function (r) { return r.json(); });
      }).then(function (d) {
        if (!d.key) throw new Error("nokey");
        return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(d.key) });
      }).then(function (s) {
        return fetch("/push/subscribe", { method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() }, body: JSON.stringify(s) });
      });
    });
  }).then(pushLabel, function (err) {         // 실패 이유를 버튼에 남긴다 (조용히 아무 일도 없던 것처럼 보이지 않게)
    b.textContent = err && err.message === "denied" ? "알림이 차단돼 있어요. 브라우저 설정에서 허용해 주세요" : "알림을 켜지 못했어요. 다시 눌러 주세요";
  });
});

// ---------- 휴대폰 전체 메뉴 ----------
function setMenu(open) {
  var m = document.getElementById("m-menu");
  var btn = document.querySelector("[data-menu-open]");
  if (!m) return;
  m.hidden = !open;
  document.body.classList.toggle("menu-open", open);
  if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  if (open) { var c = m.querySelector("[data-menu-close]"); if (c) c.focus(); }
  else if (btn) btn.focus();
}
document.addEventListener("click", function (e) {
  if (e.target.closest("[data-menu-open]")) setMenu(true);
  else if (e.target.closest("[data-menu-close]")) setMenu(false);
});
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape" && document.body.classList.contains("menu-open")) setMenu(false);
});

// ---------- 로그인 '입장' 연출: 화면이 한 번 닫혔다가 안쪽이 열린다 ----------
document.addEventListener("submit", function (e) {
  var f = e.target;
  if (!f.hasAttribute || !f.hasAttribute("data-enter") || e.defaultPrevented || f.__entering) return;
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  e.preventDefault();
  f.__entering = true;
  document.documentElement.classList.add("entering");
  setTimeout(function () { f.submit(); }, 340);
});
window.addEventListener("pageshow", function (e) {   // 뒤로 가기로 돌아왔을 때 닫힌 화면이 남지 않게
  if (e.persisted) document.documentElement.classList.remove("entering");
  document.querySelectorAll("form[data-enter]").forEach(function (f) { f.__entering = false; });
});

// ---------- 질문 작성: 적은 내용 지키기 (임시 저장 · 사진 확인 · 미리보기) ----------
(function () {
  var MAX = 20 * 1024 * 1024 - 256 * 1024;   // 서버 한도(20MB)보다 조금 작게
  function box(key) {
    return {
      get: function () { try { return JSON.parse(localStorage.getItem(key) || "null"); } catch (e) { return null; } },
      set: function (v) { try { localStorage.setItem(key, JSON.stringify(v)); } catch (e) {} },
      del: function () { try { localStorage.removeItem(key); } catch (e) {} }
    };
  }
  // 등록을 마치고 넘어온 화면이면 임시 저장을 지운다
  document.querySelectorAll("[data-draft-clear]").forEach(function (el) {
    el.getAttribute("data-draft-clear").split(" ").forEach(function (k) { box(k).del(); });
  });
  document.querySelectorAll("form[data-qform]").forEach(function (f) {
    var store = box(f.getAttribute("data-draft-key"));
    var fields = Array.prototype.filter.call(f.elements, function (el) { return ["title", "body"].indexOf(el.name) >= 0; });
    var qtypes = f.querySelectorAll("input[name=qtype]");
    function qv() { var c = f.querySelector("input[name=qtype]:checked"); return c ? c.value : ""; }
    var note = f.querySelector("[data-draft-note]");
    if (!f.hasAttribute("data-has-draft")) {        // 서버가 돌려준 내용이 없을 때만, 지난번에 쓰던 내용을 불러온다
      var d = store.get();
      if (d && fields.some(function (el) { return !el.value && d[el.name]; })) {
        fields.forEach(function (el) { if (!el.value && d[el.name]) el.value = d[el.name]; });
        if (!qv() && d.qtype) qtypes.forEach(function (r) { if (r.value === d.qtype) { r.checked = true; r.dispatchEvent(new Event("change", { bubbles: true })); } });
        if (note) note.hidden = false;
        var det = f.closest("details"); if (det) det.open = true;
      }
    }
    function save() {
      var v = {}, any = false;
      fields.forEach(function (el) { v[el.name] = el.value; if (el.value.trim()) any = true; });
      v.qtype = qv();
      if (any) store.set(v); else store.del();
    }
    var t; f.addEventListener("input", function () { clearTimeout(t); t = setTimeout(save, 400); });
    f.addEventListener("change", function (e) { if (e.target.name === "qtype") save(); });

    var wrap = f.querySelector("[data-photo]"); if (!wrap) return;
    var inp = wrap.querySelector("input[type=file]"), err = wrap.querySelector("[data-photo-err]"),
        pv = wrap.querySelector("[data-photo-preview]"), thumbs = pv.querySelector("[data-photo-thumbs]");
    var urls = [], kept = [], LIMIT = inp.multiple ? 3 : 1;
    var canAdd = inp.multiple && typeof DataTransfer === "function";       // 고른 사진에 이어 붙일 수 있는 브라우저
    var lab = wrap.querySelector("label.drop b"), base = lab ? lab.textContent : "";
    if (canAdd) inp.setAttribute("data-photo-add", "");
    function showErr(msg) { err.textContent = msg || ""; err.hidden = !msg; wrap.classList.toggle("has-err", !!msg); }
    function put(files) {                                    // 고른 사진을 입력 칸과 미리 보기에 맞춘다
      kept = files;
      if (canAdd) { var dt = new DataTransfer(); kept.forEach(function (x) { dt.items.add(x); }); inp.files = dt.files; }
      urls.forEach(function (u) { URL.revokeObjectURL(u); }); urls = []; thumbs.textContent = "";
      kept.forEach(function (file, i) {
        var u = URL.createObjectURL(file); urls.push(u);
        var box = document.createElement("div"); box.className = "photo-one";
        var im = document.createElement("img"); im.src = u; im.alt = file.name; box.appendChild(im);
        if (canAdd) {
          var x = document.createElement("button"); x.type = "button"; x.className = "photo-x"; x.textContent = "삭제";
          x.setAttribute("aria-label", (i + 1) + "번째 사진 삭제");
          x.addEventListener("click", function () { put(kept.filter(function (_, k) { return k !== i; })); });
          box.appendChild(x);
        }
        thumbs.appendChild(box);
      });
      pv.querySelector("span").textContent = kept.length ? kept.length + "장" : ""; pv.hidden = !kept.length;
      if (lab && canAdd) lab.textContent = !kept.length ? base : kept.length < LIMIT ? "사진 추가 (" + kept.length + "/" + LIMIT + "장)" : "사진 " + LIMIT + "장을 다 올렸어요";
    }
    function clearPhoto() { inp.value = ""; put([]); }
    inp.addEventListener("change", function () {
      var files = Array.prototype.slice.call(inp.files || []);
      if (!files.length) { if (canAdd) put(kept); else clearPhoto(); return; }
      for (var i = 0; i < files.length; i++) {
        var file = files[i];
        if (!/\.(png|jpe?g)$/i.test(file.name) && !/^image\/(png|jpeg)$/.test(file.type)) {
          put(canAdd ? kept : []); return showErr("PNG 및 JPG만 올릴 수 있어요. 아이폰은 스크린샷으로 올려 주세요.");
        }
        if (file.size > MAX) { put(canAdd ? kept : []); return showErr("한 장에 20MB 이하만 올릴 수 있어요."); }
      }
      var all = canAdd ? kept.concat(files) : files;
      if (all.length > LIMIT) { put(canAdd ? kept : []); return showErr("사진은 " + LIMIT + "장까지 올릴 수 있어요."); }
      showErr(""); put(all);
    });
    pv.querySelector("[data-photo-clear]").addEventListener("click", function () { clearPhoto(); inp.focus(); });
    f.addEventListener("change", function (e) {
      if (e.target.name !== "qtype") return;
      var v = qv();
      if (v !== "학습질문") showErr("");
      var t = document.getElementById("q-title");      // 유형에 맞는 제목 예시
      if (t) t.placeholder = { "행정문의": "예) 교재 환불, Release Point 해설편 2권", "학습상담": "예) 평일 공부 계획 상담" }[v] || "[교재-페이지-번호] 예) FRAMING 42p 3번";
      try {                                              // 유형의 규칙은 내용 칸·사진 칸 안 글로
        var b = document.getElementById("q-body"), bp = JSON.parse(b.getAttribute("data-ph"));
        b.placeholder = bp[v] || bp[""];
        var pn = f.querySelector("[data-photo-need]"), pp = JSON.parse(pn.getAttribute("data-ph"));
        pn.textContent = pp[v] || "PNG, JPG 3장까지, 한 장 20MB 이하";
      } catch (err) {}
      var fs = f.querySelector(".qtype-pick"); if (fs) fs.classList.remove("has-err");
    });
    f.noValidate = true;                                     // 브라우저 말풍선 대신 칸 아래에 알린다
    function need(el, msg) {
      var box = el.closest(".field"), p = box.querySelector(".field-err[data-need]");
      if (!msg) { if (p) p.remove(); box.classList.remove("has-err"); return false; }
      if (!p) { p = document.createElement("p"); p.className = "field-err"; p.setAttribute("data-need", ""); p.setAttribute("role", "alert"); box.appendChild(p); }
      p.textContent = msg; box.classList.add("has-err"); return true;
    }
    f.addEventListener("input", function (e) { if (e.target.name === "title" || e.target.name === "body") need(e.target, ""); });
    f.addEventListener("submit", function (e) {
      save();
      var ti = f.elements.title, bo = f.elements.body, bad = null;
      if (qtypes.length && !qv()) { var fs0 = f.querySelector(".qtype-pick"); if (fs0) fs0.classList.add("has-err"); bad = bad || qtypes[0]; }
      if (ti && need(ti, ti.value.trim() ? "" : "제목을 입력해 주세요.")) bad = bad || ti;
      if (bo && need(bo, bo.value.trim() ? "" : "내용을 입력해 주세요.")) bad = bad || bo;
      if (bad) { e.preventDefault(); e.stopImmediatePropagation(); bad.focus(); return; }
      if (qv() === "학습질문" && !(inp.files && inp.files.length)) {
        e.preventDefault(); e.stopImmediatePropagation();
        showErr("학습질문은 문제 사진이 필요해요. 쓴 내용은 그대로 있어요.");
        wrap.scrollIntoView({ behavior: "smooth", block: "center" });
        inp.focus();
      }
    });
  });
})();

// ---------- 조교 답변: 기본 인사말이 미리 들어 있고, 처음 누르면 가운데 빈 줄에서 바로 쓰기 시작 ----------
document.querySelectorAll("textarea[data-answer-tpl]").forEach(function (t) {
  var tpl = t.value, mark = "질문 남겨주셔서 고마워요.\n\n", at = tpl.indexOf(mark);
  if (at < 0) return;
  t.form.addEventListener("submit", function (e) {             // 인사말만 있는 채로는 보내지 않는다
    if (t.value.replace(/\s+/g, "") !== tpl.replace(/\s+/g, "")) return;
    e.preventDefault(); e.stopImmediatePropagation();
    var p = t.form.querySelector("[data-answer-need]");
    if (!p) { p = document.createElement("p"); p.className = "field-err"; p.setAttribute("data-answer-need", ""); p.setAttribute("role", "alert"); t.parentNode.appendChild(p); }
    p.textContent = "답변 내용을 입력해 주세요. 인사말만 있어요.";
    var pos = at + mark.length; t.focus(); t.setSelectionRange(pos, pos);
  }, true);
  t.addEventListener("input", function () { var p = t.form.querySelector("[data-answer-need]"); if (p) p.remove(); });
  t.addEventListener("focus", function () {
    if (t.value !== tpl) return;               // 이미 쓰기 시작했으면 그대로
    var pos = at + mark.length;
    setTimeout(function () { t.setSelectionRange(pos, pos); }, 0);
  });
});

// 뒤로: 같은 사이트에서 왔으면 이전 화면, 아니면 홈
(function () {
  var b = document.querySelector("[data-back]");
  if (!b) return;
  b.addEventListener("click", function (e) {
    var ref = document.referrer;
    if (ref && ref.indexOf(location.origin + "/") === 0 && ref !== location.href && history.length > 1) {
      e.preventDefault(); history.back();
    }
  });
})();
// 복사 버튼: data-copy="요소 id" 의 글자를 클립보드로
document.addEventListener("click", function (e) {
  var b = e.target.closest && e.target.closest("[data-copy]");
  if (!b) return;
  var el = document.getElementById(b.getAttribute("data-copy"));
  if (!el || !navigator.clipboard) return;
  navigator.clipboard.writeText(el.textContent).then(function () {
    var t = b.textContent; b.textContent = "복사됨"; setTimeout(function () { b.textContent = t; }, 1400);
  });
});
// 질문 유형이 '학습상담'일 때만 상담 조교 고르기를 보인다
(function () {
  var f = document.querySelector("form[data-qform]"), box = document.querySelector("[data-consult]"), unit = document.querySelector("[data-unit-field]");
  if (!f || !box) return;
  function sync() {
    var c = f.querySelector("input[name=qtype]:checked"), v = c ? c.value : "";
    box.hidden = v !== "학습상담"; if (unit) unit.hidden = v !== "학습질문";
    var rest = f.querySelector("[data-q-rest]"); if (rest) rest.hidden = !v;      // 유형에 따라 칸이 달라지니 유형부터 고르게 한다
  }
  f.addEventListener("change", function (e) { if (e.target.name === "qtype") sync(); }); sync();
})();
// 시험지 첨삭: 메모가 빈 문항이 있으면 저장 전에 몇 번인지 알린다
(function () {
  var f = document.querySelector(".review-form-hw");
  if (!f) return;
  f.addEventListener("submit", function (e) {
    var empty = [];
    f.querySelectorAll('input[name^="m"]').forEach(function (inp) {
      if (!inp.value.trim()) empty.push(inp.name.slice(1) + "번");
    });
    if (!empty.length || f._confirmed) { f._confirmed = false; return; }
    e.preventDefault();
    askSheet("메모가 빈 문항: " + empty.join(", ") + "\n메모 없이 보낼까요?", function () { f._confirmed = true; f.requestSubmit ? f.requestSubmit() : f.submit(); }, false, "메모 없이 보내기");
  });
})();
// 사진 크게 보기: 첨부 사진 링크를 새 탭 대신 같은 화면 위에 연다 (누르거나 Esc 로 닫기)
document.addEventListener("click", function (e) {
  var a = e.target.closest && e.target.closest('a[target="_blank"]');
  if (!a || !a.querySelector("img") || a.href.indexOf("/file/") < 0) return;
  e.preventDefault();
  var box = document.createElement("div");
  box.className = "lightbox"; box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "사진 크게 보기");
  var img = document.createElement("img"); img.src = a.href; img.alt = (a.querySelector("img").alt || "사진");
  box.appendChild(img);
  var close = function () { box.remove(); document.removeEventListener("keydown", esc); };
  var esc = function (k) { if (k.key === "Escape") close(); };
  box.addEventListener("click", close); document.addEventListener("keydown", esc);
  document.body.appendChild(box);
});

// ---------- 토스 스타일: 알림은 잠깐 떴다 사라짐, 이동 중 위쪽 줄, 그림 다 불러오면 회색 자리 해제 ----------
(function () {
  document.querySelectorAll(".flash").forEach(function (f, i) {
    var wait = (f.classList.contains("error") ? 6000 : 3200) + i * 400;
    var hide = function () { f.classList.add("is-out"); setTimeout(function () { f.remove(); }, 260); };
    var t = setTimeout(hide, wait);
    f.addEventListener("click", function () { clearTimeout(t); hide(); });
  });
  var bar = document.createElement("div");
  bar.className = "nav-progress";
  document.body.appendChild(bar);
  var go = function () { bar.classList.add("is-on"); };
  document.addEventListener("click", function (e) {
    var a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || a.target || a.hasAttribute("download")) return;
    var h = a.getAttribute("href");
    if (!h || h.charAt(0) === "#" || h.indexOf("javascript:") === 0 || a.origin !== location.origin) return;
    go();
  });
  document.addEventListener("submit", function (e) { if (!e.defaultPrevented && !e.target.target) go(); });
  window.addEventListener("pageshow", function () { bar.classList.remove("is-on"); });
  document.querySelectorAll("img").forEach(function (im) {
    var done = function () { im.classList.add("is-loaded"); };
    if (im.complete) done(); else { im.addEventListener("load", done); im.addEventListener("error", done); }
  });
})();
// 고르면 바로 이동하는 폼(data-autosubmit): 보기·이동 버튼은 숨긴다 (토스 글: 하나만 고르는 화면은 확인 버튼 없이)
document.querySelectorAll("form[data-autosubmit]").forEach(function (f) {
  f.querySelectorAll(".js-hide").forEach(function (b) { b.hidden = true; });
  f.addEventListener("change", function (e) { if (e.target.tagName === "SELECT" || e.target.type === "file") f.submit(); });
});

// 설명 버튼(원 안 물음표): 설명은 화면에 늘어놓지 않고 누르면 아래에서 올라온다 (_macros.html help)
document.addEventListener("click", function (e) {
  var btn = e.target.closest && e.target.closest("[data-help]");
  if (!btn) return;
  var tpl = btn.nextElementSibling;
  if (!tpl || tpl.tagName !== "TEMPLATE") return;
  var d = document.createElement("dialog");
  d.className = "sheet-dlg help-dlg";
  d.innerHTML = '<div class="sd-box"><h2></h2><div class="help-body"></div><button type="button" class="btn primary">확인</button></div>';
  d.querySelector("h2").textContent = tpl.getAttribute("data-help-title") || "";
  d.querySelector(".help-body").appendChild(tpl.content.cloneNode(true));
  document.body.appendChild(d);
  var close = function () { d.close(); d.remove(); btn.focus(); };
  d.addEventListener("click", function (ev) { if (ev.target === d || ev.target.closest(".btn.primary")) close(); });
  d.addEventListener("cancel", function (ev) { ev.preventDefault(); close(); });
  if (d.showModal) { d.showModal(); d.querySelector(".btn.primary").focus(); }
});

// 좁은 화면의 표: 칸마다 머리글을 달아 두면 CSS(.rowcards)가 한 줄씩 묶음으로 바꿔 보여 준다.
// 칸을 합친 표(rowspan, colspan)와 따로 이름을 붙인 표는 건드리지 않는다.
// 제목 칸은 표에 적어 둔다: <table data-rc-title="열 번호(0부터)">. 추측은 번호가 없는 표에서만 한다.
// 숫자를 견주는 표는 <table data-rc="off">: 묶음으로 바꾸지 않고 가로로 민다.
document.querySelectorAll(".is-staff main table:not(.sched):not(.sched-cal):not(.mark-table):not([data-rc=off])").forEach(function (t) {
  var fixed = t.getAttribute("data-rc-title");
  var rows = t.querySelectorAll("tr"), heads = rows.length ? rows[0].children : [];
  if (rows.length < 2 || rows[0].querySelector("td") || t.querySelector("[rowspan], [colspan]") || t.querySelectorAll("tr th:first-child").length > 1) return;
  rows[0].classList.add("rc-head");
  Array.prototype.slice.call(rows, 1).forEach(function (tr) {
    var title = null;
    Array.prototype.forEach.call(tr.children, function (td, i) {
      if (heads[i]) td.setAttribute("data-th", heads[i].innerHTML.replace(/<br\s*\/?>/g, " ").replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim());
      if (!title && td.querySelector("a[href]") && !td.querySelector("form, button")) title = td;
      if (td.textContent.trim().length > 28) td.classList.add("rc-wide");
      if (String(i) !== fixed && td.children.length === 1 && td.firstElementChild.classList.contains("badge") && td.textContent.trim() === td.firstElementChild.textContent.trim()) td.classList.add("rc-tag");
      if (!td.textContent.trim() && !td.querySelector("input, select, button, img, svg")) td.classList.add("rc-none");
    });
    if (fixed !== null && tr.children[+fixed]) title = tr.children[+fixed];
    if (!title) Array.prototype.slice.call(tr.children, 0, 3).forEach(function (td) {   // 링크가 없으면 앞 세 칸 중 글이 가장 긴 칸이 제목
      if (!td.querySelector("input, select, button, .badge") && (!title || td.textContent.trim().length > title.textContent.trim().length)) title = td;
    });
    (title || tr.children[0]).classList.add("rc-title");
  });
  t.classList.add("rowcards");
});

// 이름표 연결: 입력칸 위에 이름표만 놓인 곳(.field > label + 입력칸)을 화면 낭독기가 읽을 수 있게 for/id 로 잇는다.
// 이름표가 없는 입력칸은 칸 안 글(placeholder)을 이름으로 쓴다.
(function () {
  var n = 0;
  document.querySelectorAll(".field").forEach(function (f) {
    var lab = f.querySelector(":scope > label:not([for])"), ctl = f.querySelectorAll("input:not([type=hidden]):not([type=radio]):not([type=checkbox]), select, textarea");
    if (!lab || ctl.length !== 1 || lab.contains(ctl[0])) return;
    if (!ctl[0].id) ctl[0].id = "fld-" + (++n);
    lab.htmlFor = ctl[0].id;
  });
  document.querySelectorAll("input:not([type=hidden]), select, textarea").forEach(function (c) {
    if ((c.labels && c.labels.length) || c.getAttribute("aria-label") || c.getAttribute("aria-labelledby") || c.title) return;
    var td = c.closest("td"), name = c.getAttribute("placeholder") || (td && td.getAttribute("data-th")) || "";
    if (name) c.setAttribute("aria-label", name);
  });
})();
// 고르는 목록(모의고사 상세의 누락 학생): 반 전체 고르기, 버튼에 고른 인원
(function () {
  var bar = document.querySelector("[data-pick-bar]");
  if (!bar) return;
  var form = bar.closest("form"), ns = bar.querySelectorAll("[data-pick-n]");
  var count = function () {
    var c = form.querySelectorAll('input[name="sid"]:checked').length;
    ns.forEach(function (n) { n.textContent = c; n.closest("button").disabled = !c; });   // 0명이면 두 버튼 모두 누를 수 없다
  };
  count();
  form.addEventListener("change", function (e) {
    var g = e.target.closest("[data-pick-group]");
    if (g && e.target.hasAttribute("data-pick-all")) g.querySelectorAll('input[name="sid"]').forEach(function (c) { c.checked = e.target.checked; });
    else if (g) g.querySelector("[data-pick-all]").checked = !g.querySelector('input[name="sid"]:not(:checked)');
    count();
  });
})();
// 회차 추가: 정답을 적는 동안 몇 개인지 보인다
(function () {
  var k = document.querySelector("[data-key-count]"), out = document.querySelector("[data-key-n]"), n = document.getElementById("n_items");
  if (!k || !out) return;
  var show = function () {
    var c = k.value.replace(/[^0-9]/g, "").length, t = parseInt(n && n.value, 10) || 0;
    out.textContent = c ? c + " / " + t + "개" : "";
    out.classList.toggle("txt-danger", c > t);
  };
  k.addEventListener("input", show); if (n) n.addEventListener("input", show); show();
})();
// 출석: 바꾼 인원을 저장 버튼에 보이고, 위의 숫자를 누르는 대로 맞추고, 저장 전에 나가면 묻는다
(function () {
  var form = document.querySelector("form[data-att]");
  if (!form) return;
  var GOT = ["출석", "지각", "조퇴"], first = {}, leaving = false;
  var pick = function () {
    var now = {};
    form.querySelectorAll('input[type=radio][name^="st_"]:checked').forEach(function (r) { now[r.name] = r.value; });
    return now;
  };
  first = pick();
  var nEl = form.querySelector("[data-att-n]"), pEl = document.querySelector("[data-att-present]"),
      cEl = document.querySelector("[data-att-checked]"), dEl = document.querySelector("[data-att-dirty]");
  var changed = function () {
    var now = pick(), n = 0, k;
    for (k in now) if (now[k] !== (first[k] || "")) n++;
    return n;
  };
  var show = function () {
    var now = pick(), n = changed(), p = 0, c = 0, k;
    for (k in now) { if (now[k]) c++; if (GOT.indexOf(now[k]) >= 0) p++; }
    if (nEl) nEl.textContent = n ? " (변경 " + n + "명)" : "";
    if (pEl) pEl.textContent = p;
    if (cEl) cEl.textContent = c;
    if (dEl) dEl.hidden = !n;
  };
  form.addEventListener("change", show);
  // 고른 칸을 한 번 더 누르면 지운다 (누르기 전에 이미 골라져 있었는지 기억해 둔다)
  var pressed = null, wasOn = false;
  form.addEventListener("pointerdown", function (e) {
    var l = e.target.closest(".ar-opt"); pressed = l ? l.querySelector("input") : null; wasOn = !!(pressed && pressed.checked);
  });
  form.addEventListener("click", function (e) {
    var i = e.target.closest(".ar-opt input");
    if (!i || i !== pressed || !wasOn) return;
    var none = form.querySelector('input.ar-none[name="' + i.name + '"]');
    if (none) { none.checked = true; show(); }
    pressed = null;
  });
  form.addEventListener("submit", function () { leaving = true; });
  document.addEventListener("submit", function (e) { if (e.target !== form && e.target.closest(".card") === form.closest(".card")) leaving = false; }, true);
  document.addEventListener("click", function (e) {
    var a = e.target.closest("a[href]");
    if (!a || leaving || !changed() || a.target === "_blank" || a.getAttribute("href").charAt(0) === "#") return;
    e.preventDefault();
    askSheet("저장하지 않은 출석 " + changed() + "명이 있어요. 나갈까요?", function () { leaving = true; location.href = a.href; }, false, "나가기");
  });
  window.addEventListener("beforeunload", function (e) { if (!leaving && changed()) { e.preventDefault(); e.returnValue = ""; } });
})();
// 진도 일정표(데스크톱): 열면 이번 주(없으면 가장 최근 주차)가 먼저 보이게 표 안에서만 스크롤
(function () {
  var r = document.querySelector(".sched tr[data-sched-focus]");
  if (!r) return;
  var w = r.closest(".sched-wrap"), h = w && w.querySelector("thead");
  if (w && w.offsetParent) w.scrollTop = Math.max(0, r.offsetTop - (h ? h.offsetHeight : 0));
})();

// ---------- 빈 칸으로 냈을 때: 브라우저의 말풍선 대신 그 칸 아래에 한 줄 ----------
// 폼마다 따로 쓰지 않는다. required, type, pattern 같은 표준 속성만 보고 여기서 한꺼번에 처리한다.
(function () {
  var first = null;
  var nameOf = function (el) {
    var grp = el.type === "radio" && el.closest(".field"), head = grp && grp.querySelector(":scope > label");   // 라디오 묶음은 묶음의 이름
    var t = (head && head.textContent) || (el.type !== "radio" && el.labels && el.labels[0] && el.labels[0].textContent) || el.getAttribute("aria-label") || "";
    return t.replace(/\(.*?\)/g, "").replace(/\s+/g, " ").trim();
  };
  var josa = function (w) { var c = w.charCodeAt(w.length - 1); return c >= 0xAC00 && c <= 0xD7A3 ? ((c - 0xAC00) % 28 ? "을" : "를") : "을(를)"; };
  var textOf = function (el) {
    var n = nameOf(el), v = el.validity;
    if (el.type === "file") return "파일을 선택해 주세요.";
    if (el.type === "checkbox") return "체크해 주세요.";
    if (v.valueMissing) return n ? n + josa(n) + " " + (el.tagName === "SELECT" || el.type === "radio" ? "선택" : "입력") + "해 주세요." : "입력해 주세요.";
    if (v.tooShort) return (n ? n + josa(n) + " " : "") + el.minLength + "자 이상 입력해 주세요.";
    return (n ? n + " " : "") + "형식을 확인해 주세요.";
  };
  var boxOf = function (el) { return el.closest(".field") || el.closest("label") || el.parentNode; };
  document.addEventListener("invalid", function (e) {
    var el = e.target, form = el.form;
    if (!form || form.noValidate || !boxOf(el)) return;
    e.preventDefault();
    var box = boxOf(el), p = box.querySelector("[data-auto-err]"), row = box.closest(".row");
    el.setAttribute("aria-invalid", "true");
    if (!p && row && row.querySelector("[data-auto-err]")) return;      // 한 줄에는 글을 하나만 (좁은 칸에서 옆 글과 겹친다). 나머지는 빨간 테두리로
    if (!p) { p = document.createElement("p"); p.className = "field-err"; p.setAttribute("data-auto-err", ""); p.setAttribute("role", "alert"); box.appendChild(p); }
    p.textContent = textOf(el); el.setAttribute("aria-invalid", "true");
    if (!first) {
      first = el; var d = el.closest("details"); if (d) d.open = true;
      setTimeout(function () { try { first.focus({ preventScroll: true }); } catch (x) {} boxOf(first).scrollIntoView({ block: "center", behavior: "smooth" }); first = null; }, 0);
    }
  }, true);
  var clear = function (e) {
    var el = e.target; if (!el.form || !el.hasAttribute || !el.hasAttribute("aria-invalid") || !el.checkValidity || !el.validity.valid) return;
    el.removeAttribute("aria-invalid"); var p = boxOf(el) && boxOf(el).querySelector("[data-auto-err]"); if (p) p.remove();
  };
  document.addEventListener("input", clear, true); document.addEventListener("change", clear, true);
})();

// ---------- 표의 글 정렬: 그 열의 글이 짧으면 가운데, 길면 왼쪽 (2026-11-30 운영자 결정) ----------
// 숫자 열(.num)과 버튼이 든 칸은 건드리지 않는다. 열마다 가장 긴 글의 길이로 정해서 한 열 안에서는 정렬이 같다.
(function () {
  var LONG = 12;                                       // 이 글자 수를 넘는 글이 있으면 그 열은 왼쪽
  document.querySelectorAll("main table").forEach(function (t) {
    var rows = [].slice.call(t.querySelectorAll("tr")).filter(function (r) { return r.querySelector("td"); });
    if (!rows.length) return;
    var cols = {};
    rows.forEach(function (r) {
      var i = 0;
      [].slice.call(r.children).forEach(function (c) {
        var span = c.colSpan || 1;
        if (c.tagName === "TD" && span === 1 && !c.classList.contains("num") && !c.querySelector("button, input, select, form")) {
          var n = (c.textContent || "").replace(/\s+/g, " ").trim().length;
          (cols[i] = cols[i] || { max: 0, cells: [] }).cells.push(c);
          if (n > cols[i].max) cols[i].max = n;
        }
        i += span;
      });
    });
    Object.keys(cols).forEach(function (k) {
      var cls = cols[k].max > LONG ? "al-left" : "al-center";
      cols[k].cells.forEach(function (c) { c.classList.add(cls); });
    });
  });
})();

// ---------- 파일 끌어다 놓기 (2026-11-30 운영자 결정) ----------
// 파일 칸이 하나뿐인 폼이나 카드 위에 놓으면 그 칸에 들어간다. 사진 칸(.drop-input)은 담기만 하고,
// 파일만 받는 칸(채점 엑셀, 문항 그림, CSV)은 바로 등록한다. 칸 밖에 놓은 파일이 브라우저에서 열려 화면이 넘어가는 것도 막는다.
(function () {
  var hot = null;
  var isFiles = function (e) { var t = e.dataTransfer && e.dataTransfer.types; return !!t && [].indexOf.call(t, "Files") >= 0; };
  var inputOf = function (el) {
    for (; el && el.querySelectorAll && el !== document.body; el = el.parentNode) {            // 본문(main)까지만 본다. 메뉴 위에 놓은 것은 받지 않는다
      var q = el.querySelectorAll("input[type=file]:not([disabled])");
      if (q.length === 1) return q[0].closest("details:not([open])") ? null : q[0];
      if (q.length > 1) return null;
      if (el.tagName === "MAIN") return null;
    }
    return null;
  };
  var zoneOf = function (inp) { return (inp.id && inp.form && inp.form.querySelector('label.drop[for="' + inp.id + '"]')) || inp.form || inp.parentNode; };
  var mark = function (z) { if (hot === z) return; if (hot) hot.classList.remove("is-dragover"); hot = z; if (z) z.classList.add("is-dragover"); };
  var fits = function (inp, f) {
    var acc = (inp.getAttribute("accept") || "").toLowerCase().split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    if (!acc.length) return true;
    var name = f.name.toLowerCase(), type = (f.type || "").toLowerCase();
    return acc.some(function (a) { return a.charAt(0) === "." ? name.slice(-a.length) === a : (a.slice(-2) === "/*" ? type.indexOf(a.slice(0, -1)) === 0 : type === a); });
  };
  document.addEventListener("dragover", function (e) {
    if (!isFiles(e)) return;
    e.preventDefault();
    var inp = inputOf(e.target);
    e.dataTransfer.dropEffect = inp ? "copy" : "none";
    mark(inp ? zoneOf(inp) : null);
  });
  document.addEventListener("dragleave", function (e) { if (!e.relatedTarget) mark(null); });
  document.addEventListener("drop", function (e) {
    if (!isFiles(e)) return;
    e.preventDefault(); mark(null);
    var inp = inputOf(e.target);
    if (!inp) return;
    var files = [].filter.call(e.dataTransfer.files, function (f) { return fits(inp, f); });
    if (!inp.multiple) files = files.slice(0, 1);
    var box = inp.closest(".field") || inp.parentNode, p = box.querySelector("[data-auto-err]");
    if (!files.length) {
      if (!p) { p = document.createElement("p"); p.className = "field-err"; p.setAttribute("data-auto-err", ""); p.setAttribute("role", "alert"); box.appendChild(p); }
      p.textContent = "이 칸에 등록할 수 없는 파일이에요.";
      return;
    }
    if (p) p.remove();
    var dt = new DataTransfer(); files.forEach(function (f) { dt.items.add(f); });
    inp.files = dt.files;
    inp.dispatchEvent(new Event("change", { bubbles: true }));
    if (!inp.classList.contains("drop-input") && inp.form) { if (inp.form.requestSubmit) inp.form.requestSubmit(); else inp.form.submit(); }
  });
})();

// 저장 단추를 연달아 눌러도 한 번만 보낸다 (같은 글이 두 번 등록되는 것 방지). 5초 뒤에는 다시 보낼 수 있다
document.addEventListener("submit", function (e) {
  var f = e.target;
  if (!f || (f.method || "").toLowerCase() !== "post") return;
  if (f._sent) { e.preventDefault(); return; }
  setTimeout(function () {                                   // 확인 창이나 검사에서 막힌 제출은 세지 않는다
    if (e.defaultPrevented) return;
    f._sent = true;
    setTimeout(function () { f._sent = false; }, 5000);
  }, 0);
});
