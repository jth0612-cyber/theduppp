// 학부모 문자 (templates/teacher/sms.html): 반마다 고른 학생 수와 고른 인원 합계를 바로 보여 준다
(function () {
  var form = document.querySelector("[data-sms]"); if (!form) return;
  var all = form.querySelector("input[name=all]"), sum = form.querySelector("[data-sms-sum]");
  var picks = [].slice.call(form.querySelectorAll(".sms-pick"));
  var run = function () {
    var total = 0;
    picks.forEach(function (p) {
      var n = +p.getAttribute("data-n"), cls = p.querySelector("input[name=cls]").checked, k = p.querySelectorAll("input[name=sid]:checked").length;
      var part = p.querySelector("[data-sms-part]"); if (part) part.textContent = !cls && k ? " " + n + "명 중 " + k + "명" : "";
      total += cls ? n : k;
    });
    if (all.checked) total = +form.getAttribute("data-total");
    sum.hidden = !total; sum.querySelector("b").textContent = total;
  };
  form.addEventListener("change", run); run();
})();
