// 앱(Capacitor) 안에서만: 주요 버튼과 아래 탭을 누르면 짧은 진동. 플러그인: @capacitor/haptics
// click 에만 울린다. pointerdown 에 걸면 화면을 밀려고 손을 댈 때마다 울린다 (테스터 의견 2026-12-09)
(function () {
  var H = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Haptics;
  if (!H) return;
  document.addEventListener("click", function (e) {
    if (e.target.closest(".btn.primary, .m-tabs a")) H.impact({ style: "LIGHT" }).catch(function () {});
  });
})();

// 안드로이드 뒤로 가기: 홈과 로그인 화면에서 2초 안에 두 번 누르면 앱을 닫는다 (운영자 결정 2026-12-09). 다른 화면에서는 앞 화면으로 간다.
// @capacitor/app 은 듣는 쪽이 없으면 더 돌아갈 곳이 없을 때 아무것도 하지 않아서, 아무리 눌러도 앱이 꺼지지 않았다.
// 소도시 명상 방(#w3)은 위 막대에 로고가 있지만 홈이 아니다
(function () {
  var A = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.App;
  if (!A || !A.addListener) return;
  var last = 0, tip = null;
  A.addListener("backButton", function (e) {
    var root = !document.querySelector(".shell") || (document.querySelector(".m-top .m-brand") && !document.getElementById("w3"));
    if (!root && e.canGoBack) return history.back();
    if (Date.now() - last < 2000) return A.exitApp();
    last = Date.now();
    if (tip) tip.remove();
    tip = document.createElement("div"); tip.className = "flash"; tip.setAttribute("role", "status"); tip.textContent = "한 번 더 누르면 종료돼요";
    document.body.appendChild(tip);
    setTimeout(function () { if (tip) { tip.remove(); tip = null; } }, 2000);
  });
})();

// 방해 금지 (안드로이드 앱만: app/android 의 DndPlugin). 공부 시간을 측정하는 동안과 소도시 명상 방에 있는 동안 켠다 (운영자 결정 2026-12-09).
// 학생이 [data-dnd] 버튼으로 끄면 쓰지 않는다. 설정의 "방해 금지 접근" 허용이 필요해서, 처음 한 번은 물어보고 설정 화면을 연다.
(function () {
  var D = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Dnd;
  if (!D) return;
  var asking = false;                                    // 설정 화면에 다녀오는 중
  var room = !!document.getElementById("w3");            // 방에 있는 동안은 계속 켠다
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return "0"; } }
  function put(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  function want() { return get("dnd") !== "0"; }         // 끈 적이 없으면 쓴다
  function need() { return room || !!document.querySelector("[data-timer-run]"); }
  function set(on) { return D.set({ on: !!on && want() }).catch(function () {}); }
  window.THDnd = { set: room ? function () {} : set };   // world3d.js 가 자리에서 일어날 때 부르는 끄기는 방 안에서는 받지 않는다
  var btns = document.querySelectorAll("[data-dnd]");
  function paint(granted) {
    var on = want() && granted;
    document.querySelectorAll("[data-dnd-note]").forEach(function (p) { p.hidden = false; });
    btns.forEach(function (b) { b.hidden = false; b.setAttribute("aria-pressed", on ? "true" : "false"); b.textContent = on ? "방해 금지 켜짐" : "방해 금지 꺼짐"; });
  }
  function refresh() {
    D.status().then(function (s) {
      if (asking) { asking = false; if (s.granted) put("dnd", "1"); }
      if (s.granted) set(need());
      else if (need() && want() && get("dnd_asked") !== "1") {   // 처음 한 번만 묻는다. 그 뒤로는 버튼으로 켠다
        put("dnd_asked", "1");
        if (window.confirm("집중하는 동안 방해 금지를 켤까요? 설정에서 THedu를 허용해야 해요.")) { asking = true; D.request(); }
      }
      paint(s.granted);
    }).catch(function () {});
  }
  btns.forEach(function (b) {
    b.addEventListener("click", function () {
      D.status().then(function (s) {
        if (s.granted && want()) { put("dnd", "0"); D.set({ on: false }).catch(function () {}); paint(true); }
        else if (s.granted) { put("dnd", "1"); set(need()); paint(true); }
        else { put("dnd", "1"); asking = true; D.request(); }   // 허용 화면을 연다. 돌아오면 refresh 가 이어서 켠다
      }).catch(function () {});
    });
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
  refresh();
})();
