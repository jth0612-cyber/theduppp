// 통과 Quiz 목록의 TOPIC 찾기 (templates/student/games/sci_hub.html). 번호("7", "07")나 단원명 일부로 거른다
(function () {
  var box = document.querySelector("[data-qz-find]"), list = document.querySelector("[data-qz-list]"), none = document.querySelector("[data-qz-none]");
  if (!box || !list) return;
  var rows = [].slice.call(list.children);
  box.hidden = false;
  box.addEventListener("input", function () {
    var q = box.value.replace(/\s+/g, "").toLowerCase(), num = /^\d+$/.test(q) ? String(parseInt(q, 10)) : null, n = 0;
    rows.forEach(function (li) {
      var no = li.querySelector(".qz-no").textContent.trim(), name = li.querySelector("b").textContent.replace(/\s+/g, "").toLowerCase();
      var ok = !q || (num !== null ? String(parseInt(no, 10)).indexOf(num) === 0 : name.indexOf(q) >= 0);
      li.hidden = !ok; if (ok) n++;
    });
    none.hidden = n > 0;
  });
})();
