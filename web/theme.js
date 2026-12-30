"use strict";
// 화면이 그려지기 전에 바탕, 글꼴, 줄 간격, 글자 크기를 정한다. 그래서 켤 때 다른 색이 번쩍이지 않는다.
(function () {
  const root = document.documentElement;
  const BAR = { dark: "#0B0D10", sepia: "#F6F1E3", light: "#FAF8F4" };
  // 이름: [고를 수 있는 값, 처음 값]
  const ALL = {
    theme: [["dark", "sepia", "light"], "dark"], font: [["gothic", "serif"], "gothic"], lead: [["1", "2", "3"], "2"],
    size: [["1", "2", "3", "4"], "2"], cue: [["0", "1"], "0"], mode: [["one", "read"], "one"],
  };
  const load = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
  function apply(k, v) {
    root.dataset[k] = ALL[k][0].includes(v) ? v : ALL[k][1];
    const meta = k === "theme" && document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = BAR[root.dataset.theme];
  }
  for (const k of Object.keys(ALL)) apply(k, load(k));
  window.lexView = {
    get: (k) => root.dataset[k],
    set(k, v) { apply(k, v); try { localStorage.setItem(k, root.dataset[k]); } catch { /* 저장이 막힌 창 */ } },
  };
})();
