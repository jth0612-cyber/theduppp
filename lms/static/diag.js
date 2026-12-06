// 시험지 유형 진단 (templates/study/diag.html): 쪽 넘기기, 남은 필수 문항 수, 빈 문항으로 이동. 스크립트가 없으면 한 화면에 다 보인다.
(function () {
  var form = document.querySelector("[data-dg]"); if (!form) return;
  var pages = [].slice.call(form.querySelectorAll("[data-dg-page]")), req = [].slice.call(form.querySelectorAll("[data-req]"));
  var prev = form.querySelector("[data-dg-prev]"), next = form.querySelector("[data-dg-next]"), submit = form.querySelector("[data-dg-submit]");
  var need = form.querySelector("[data-dg-need]"), left = form.querySelector("[data-dg-left]"), bar = form.querySelector("[data-dg-bar]"), at = 0;
  var empty = function (f) { return !f.querySelector("input:checked"); };
  var count = function () { var n = req.filter(empty).length; left.textContent = n; bar.value = req.length - n; left.parentNode.hidden = !n; form.querySelector("[data-dg-done]").hidden = !!n; };
  var show = function (i, target) {
    at = i;
    var intro = document.querySelector("[data-dg-intro]"), pg = form.querySelector("[data-dg-pg]");
    if (intro) intro.hidden = i > 0;
    pg.hidden = pages.length < 2; pg.textContent = (i + 1) + " / " + pages.length;
    pages.forEach(function (p, k) { p.hidden = k !== i; });
    prev.hidden = i === 0; next.hidden = i === pages.length - 1; submit.hidden = !next.hidden; need.hidden = true;
    if (target) target.scrollIntoView({ block: "center" }); else window.scrollTo(0, 0);
  };
  var firstEmpty = function (list) {                          // 빈 문항에 표시하고 첫 문항을 돌려준다
    var miss = list.filter(empty); miss.forEach(function (f) { f.classList.add("is-need"); });
    if (miss[0]) miss[0].appendChild(need);
    return miss[0];
  };
  var go = function (f) { show(pages.indexOf(f.closest("[data-dg-page]")), f); need.hidden = false; };
  form.addEventListener("change", function (e) { var f = e.target.closest("[data-req]"); if (f) f.classList.remove("is-need"); need.hidden = true; count(); });
  prev.addEventListener("click", function () { show(at - 1); });
  next.addEventListener("click", function () {
    var f = firstEmpty([].slice.call(pages[at].querySelectorAll("[data-req]")));
    if (f) { need.hidden = false; f.scrollIntoView({ block: "center" }); } else show(at + 1);
  });
  form.addEventListener("submit", function (e) { var f = firstEmpty(req); if (f) { e.preventDefault(); go(f); } });
  count();
  var marked = form.querySelector(".is-need");
  if (marked) go(marked); else show(0);
})();
