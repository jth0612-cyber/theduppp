// 오답 체크 (templates/study/wrong_check.html): 틀린 문항을 하나씩 → O/X 물음 → (O 이면) 번호판 → 저장
(function () {
  var form = document.querySelector("[data-wc]"); if (!form) return;
  var steps = [].slice.call(form.querySelectorAll("[data-step]"));
  var prev = form.querySelector("[data-prev]"), next = form.querySelector("[data-next]"), done = form.querySelector("[data-done]");
  var i = 0;
  // 이유를 아직 고르지 않은 첫 문항에서 시작한다. 모두 골랐으면 처음부터 다시 본다.
  for (var k = 0; k < steps.length; k++) {
    if (steps[k].dataset.step === "reason" && !steps[k].querySelector("input:checked")) { i = k; break; }
  }
  function show(focus) {
    steps.forEach(function (s, k) { s.hidden = k !== i; });
    var kind = steps[i].dataset.step;
    prev.hidden = i === 0;
    next.hidden = kind !== "reason";                       // O/X 는 고르는 순간 넘어간다
    done.hidden = kind !== "grid";
    if (kind === "reason") next.disabled = !steps[i].querySelector("input:checked");
    if (focus) { var h = steps[i].querySelector("h2"); window.scrollTo(0, 0); if (h) h.focus({ preventScroll: true }); }
  }
  // 문항을 넘길 때마다 그 문항만 저장한다 (중간에 나가도 남는다)
  function save(step) {
    var fd = new FormData();
    fd.append("csrf_token", form.querySelector('[name="csrf_token"]').value); fd.append("auto", "1");
    step.querySelectorAll("input:checked").forEach(function (c) { fd.append(c.name, c.value); });
    fetch(form.action || location.href, { method: "POST", body: fd, credentials: "same-origin", keepalive: true }).catch(function () {});
  }
  next.addEventListener("click", function () { save(steps[i]); i++; show(true); });
  prev.addEventListener("click", function () { i--; show(true); });
  form.addEventListener("change", function (e) {
    var kind = steps[i].dataset.step;
    if (kind === "reason") next.disabled = !steps[i].querySelector("input:checked");
    if ((e.target.name === "unsure" || e.target.name === "guess") && e.target.checked) {   // 한 문항은 한쪽에만
      var o = form.querySelector('input[name="' + (e.target.name === "unsure" ? "guess" : "unsure") + '"][value="' + e.target.value + '"]');
      if (o) o.checked = false;
    }
    if (e.target.name === "lucky") {
      if (e.target.value === "1") { i++; show(true); }
      else form.requestSubmit ? form.requestSubmit() : form.submit();
    }
  });
  // 다시 들어와 O 가 이미 골라져 있으면 change 가 안 일어나므로, 누르기만 해도 번호판으로 넘어간다
  form.addEventListener("click", function (e) {
    if (e.target.name === "lucky" && e.target.value === "1" && steps[i].dataset.step === "ask") setTimeout(function () {
      if (steps[i].dataset.step === "ask") { i++; show(true); }
    }, 0);
  });
  show(false);
})();
