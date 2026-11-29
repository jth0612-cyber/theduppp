// 오답 기록 (templates/student/analysis.html 의 오답 분석 안): 문항 카드에서 이유를 고르면 그 문항만 바로 저장한다.
// 맞힌 문항은 번호판 하나에서, 위에 켜 둔 쪽(확신 없음, 찍음)으로 칠한다. 저장은 views/study.py 의 wrong_check.
(function () {
  var root = document.querySelector("[data-wr]"); if (!root) return;
  var url = root.dataset.url, csrf = root.dataset.csrf;
  var stateEl = root.querySelector("[data-wr-state]"), first = root.querySelector("[data-wr-first]");
  var toBoard = root.querySelector("[data-wr-toboard]"), hint = root.querySelector("[data-wr-hint]");
  var failed = {};                                           // 저장하지 못한 문항 번호
  var items = [].slice.call(root.querySelectorAll("[data-wr-item]"));
  var chain = {};                                            // 문항마다 저장을 한 줄로 세운다 (빨리 눌러도 마지막 선택이 남게)

  function picked(li) { return li.querySelectorAll(".wr-opt input:checked"); }
  function refresh() {
    var left = items.filter(function (li) { return !picked(li).length; });
    var bad = Object.keys(failed), ask = !left.length && root.dataset.asked !== "1";
    if (stateEl) stateEl.textContent = bad.length ? bad[0] + "번을 저장하지 못했어요" : left.length ? "이유 " + left.length + "문항 남음" : ask ? "맞힌 문항 확인 남음" : "기록 완료";
    if (first) { first.hidden = !left.length; if (left.length) first.href = "#" + left[0].id; }
    if (toBoard) toBoard.hidden = !ask;
    if (hint) hint.textContent = left.length ? "틀린 문항마다 이유를 선택해 주세요. 여러 개 선택할 수 있어요." : ask ? "이유를 모두 선택했어요. 맞힌 문항만 확인하면 끝나요." : "";
  }
  function save(li) {
    var tag = li.querySelector("[data-wr-saved]");
    tag.textContent = "저장 중"; tag.classList.remove("is-fail");
    li.querySelectorAll(".wr-opt").forEach(function (o) { o.removeAttribute("data-saved"); });
    chain[li.id] = (chain[li.id] || Promise.resolve()).then(function () {
      var fd = new FormData(), no = li.dataset.wrItem, now = picked(li);
      fd.append("csrf_token", csrf); fd.append("auto", "1"); fd.append("item", no);
      now.forEach(function (c) { fd.append("r" + no, c.value); });
      return fetch(url, { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        tag.textContent = "";
        now.forEach(function (c) { c.closest(".wr-opt").setAttribute("data-saved", ""); });   // 누른 칸 안에 '저장됨'
        delete failed[no]; refresh();
      });
    }).catch(function () {
      failed[li.dataset.wrItem] = 1; refresh();
      tag.classList.add("is-fail"); tag.textContent = "저장하지 못했어요. ";
      var b = document.createElement("button"); b.type = "button"; b.className = "link"; b.textContent = "다시 저장";
      b.addEventListener("click", function () { save(li); });
      tag.appendChild(b);
    });
  }
  items.forEach(function (li) {
    li.addEventListener("change", function (e) {
      if (!e.target.closest(".wr-opt")) return;
      var n = picked(li).length, more = li.querySelector(".wr-more");
      li.classList.toggle("is-picked", !!n);
      if (n && more) more.open = true;                       // 이유를 고르면 선지 분석이 펼쳐진다
      save(li); refresh();
    });
  });

  var board = document.querySelector("[data-wr-board]");
  if (board) {
    var brush = "unsure", info = board.querySelector("[data-wr-info]");
    var none = board.querySelector('button[name=lucky][value="0"]'), done = board.querySelector('button[name=lucky][value="1"]');
    var sync = function () {                                 // 번호를 골랐으면 '확인'만, 안 골랐으면 '해당 없어요'만 누를 수 있다
      var n = board.querySelectorAll('.wr-grid button[data-state]:not([data-state=""])').length;
      if (none) none.hidden = n > 0;
      if (done) { done.disabled = !n; done.textContent = n ? n + "문항 확인" : "확인"; }
    };
    sync();
    var NAME = { unsure: "확신 없음", guess: "찍음", "": "" };
    board.addEventListener("click", function (e) {
      var b = e.target.closest("[data-brush]"), c = e.target.closest(".wr-grid button");
      if (b) {
        brush = b.dataset.brush;
        board.querySelectorAll("[data-brush]").forEach(function (x) { var on = x === b; x.classList.toggle("is-on", on); x.setAttribute("aria-pressed", on); });
      } else if (c) {
        c.dataset.state = c.dataset.state === brush ? "" : brush;        // 같은 쪽으로 다시 누르면 푼다
        c.querySelector("small").textContent = NAME[c.dataset.state];
        if (info) info.textContent = c.dataset.info ? c.dataset.no + "번 " + c.dataset.info : "";
        sync();
      }
    });
    board.addEventListener("submit", function (e) {
      board.querySelectorAll("input[data-gen]").forEach(function (x) { x.remove(); });
      if (!e.submitter || e.submitter.value !== "1") return;              // 해당 없어요: 번호를 보내지 않는다
      board.querySelectorAll(".wr-grid button").forEach(function (c) {
        if (!c.dataset.state) return;
        var i = document.createElement("input"); i.type = "hidden"; i.name = c.dataset.state; i.value = c.dataset.no; i.setAttribute("data-gen", "");
        board.appendChild(i);
      });
    });
  }
  refresh();
})();
