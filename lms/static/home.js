// 첫 화면: 요소가 화면에 들어올 때 아래에서 떠오르며 나타난다. 함께 들어온 것은 조금씩 차례로.
(function () {
  var els = [].slice.call(document.querySelectorAll("[data-reveal]"));
  if (!els.length || !("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  document.documentElement.classList.add("rv");
  var io = new IntersectionObserver(function (entries) {
    var n = 0;
    entries.forEach(function (e) {
      if (!e.isIntersecting) return;
      e.target.style.setProperty("--rv-d", n++ * 90 + "ms");
      e.target.classList.add("is-in"); io.unobserve(e.target);
    });
  }, { rootMargin: "0px 0px -8% 0px" });
  els.forEach(function (el) { io.observe(el); });
})();
