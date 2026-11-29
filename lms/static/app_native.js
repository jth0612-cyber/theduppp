// 앱(Capacitor) 안에서만: 주요 버튼·탭·홈 아이콘을 누르면 짧은 진동. 플러그인: @capacitor/haptics
(function () {
  var H = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Haptics;
  if (!H) return;
  document.addEventListener("pointerdown", function (e) {
    if (e.target.closest(".btn.primary, .m-tabs a, .tabs a, .ah-apps a, .ah-stats a, .ah-card, .ah-now"))
      H.impact({ style: "LIGHT" }).catch(function () {});
  }, { passive: true });
})();

// 집중하는 동안 방해 금지 (안드로이드 앱만: app/android 의 DndPlugin). 학생이 [data-dnd] 버튼으로 켜 둔 경우에만 쓴다.
// 소도시 명상(world3d.js)은 집중을 시작하고 끝낼 때 window.THDnd.set 을 부른다. 내 공부의 측정은 화면이 열릴 때 상태를 보고 맞춘다.
(function () {
  var D = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Dnd;
  if (!D) return;
  var asking = false;                                    // 설정 화면에 다녀오는 중
  function want() { try { return localStorage.getItem("dnd") === "1"; } catch (e) { return false; } }
  function save(on) { try { localStorage.setItem("dnd", on ? "1" : "0"); } catch (e) {} }
  function running() { return !!document.querySelector("[data-timer-run]"); }
  function set(on) { return D.set({ on: !!on && want() }).catch(function () {}); }
  window.THDnd = { set: set };
  var btns = document.querySelectorAll("[data-dnd]");
  function paint(granted) {
    var on = want() && granted;
    document.querySelectorAll("[data-dnd-note]").forEach(function (p) { p.hidden = false; });
    btns.forEach(function (b) { b.hidden = false; b.setAttribute("aria-pressed", on ? "true" : "false"); b.textContent = on ? "방해 금지 켜짐" : "방해 금지 꺼짐"; });
  }
  function refresh() {
    D.status().then(function (s) {
      if (asking) { asking = false; if (s.granted) { save(true); if (running()) set(true); } }
      if (!s.granted && want()) save(false);             // 설정에서 허용을 거둔 경우
      paint(s.granted);
    }).catch(function () {});
  }
  btns.forEach(function (b) {
    b.addEventListener("click", function () {
      if (want()) { save(false); D.set({ on: false }).catch(function () {}); return paint(true); }
      D.status().then(function (s) {
        if (s.granted) { save(true); paint(true); if (running()) set(true); }
        else { asking = true; D.request(); }             // 허용 화면을 연다. 돌아오면 refresh 가 이어서 켠다
      }).catch(function () {});
    });
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
  refresh();
  if (!document.getElementById("w3")) set(running());     // 3D 방은 world3d.js 가 직접 켜고 끈다
})();
