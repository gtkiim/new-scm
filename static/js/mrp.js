// 구매 MRP 등록 화면: 품목코드 찾기, 품목명 보여 주기, 줄 추가
(function () {
  var script = document.currentScript;
  var url = script.getAttribute("data-lookup");
  var list = document.getElementById("mrp-items");
  var table = document.getElementById("mrp-demands");
  if (!table) return;
  var names = {};
  var timer;

  function showName(input) {
    var cell = input.closest("tr").querySelector(".mrp-name");
    var code = input.value.trim();
    if (!cell) return;
    if (names[code]) { cell.textContent = names[code]; return; }
    cell.textContent = "";
    if (code.length < 2) return;
    fetch(url + "?q=" + encodeURIComponent(code), {credentials: "same-origin"})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        data.items.forEach(function (it) { names[it.code] = it.name + (it.unit ? " (" + it.unit + ")" : ""); });
        cell.textContent = names[code] || (data.items.length ? "" : "등록되지 않은 품목");
      });
  }

  function suggest(input) {
    var q = input.value.trim();
    if (q.length < 2) return;
    clearTimeout(timer);
    timer = setTimeout(function () {
      fetch(url + "?q=" + encodeURIComponent(q), {credentials: "same-origin"})
        .then(function (r) { return r.json(); })
        .then(function (data) {
          list.innerHTML = "";
          data.items.forEach(function (it) {
            names[it.code] = it.name + (it.unit ? " (" + it.unit + ")" : "");
            var o = document.createElement("option");
            o.value = it.code;
            o.label = it.name;
            list.appendChild(o);
          });
        });
    }, 200);
  }

  table.addEventListener("input", function (e) {
    if (e.target.classList.contains("mrp-item")) suggest(e.target);
  });
  table.addEventListener("change", function (e) {
    if (e.target.classList.contains("mrp-item")) showName(e.target);
  });
  table.querySelectorAll(".mrp-item").forEach(function (i) { if (i.value) showName(i); });

  // 생산오더번호 MRP: 번호를 넣으면 품목, 남은 수량, 완료예정일을 보여 줌
  var orderUrl = script.getAttribute("data-order-lookup");
  function showOrder(input) {
    var cell = input.closest("tr").querySelector(".mrp-name");
    var n = input.value.trim();
    if (!cell || !orderUrl) return;
    cell.textContent = "";
    if (!/^\d+$/.test(n)) return;
    fetch(orderUrl + "?n=" + encodeURIComponent(n), {credentials: "same-origin"})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (input.value.trim() !== n) return;
        cell.textContent = d.problem ? d.problem
          : d.item_code + " " + d.item_name + " · 남은 수량 " + d.remaining + " · 완료예정 " + (d.due || "-");
        cell.classList.toggle("bad-text", !!d.problem);
      });
  }
  table.addEventListener("change", function (e) {
    if (e.target.classList.contains("mrp-order")) showOrder(e.target);
  });
  table.querySelectorAll(".mrp-order").forEach(function (i) { if (i.value) showOrder(i); });

  document.getElementById("mrp-add-row").addEventListener("click", function () {
    var total = document.getElementById("id_d-TOTAL_FORMS");
    var n = parseInt(total.value, 10);
    var rows = table.tBodies[0].rows;
    var row = rows[rows.length - 1].cloneNode(true);
    row.querySelectorAll("input").forEach(function (i) {
      i.name = i.name.replace(/d-\d+-/, "d-" + n + "-");
      i.id = i.id.replace(/d-\d+-/, "d-" + n + "-");
      i.value = "";
    });
    row.querySelectorAll(".errorlist").forEach(function (el) { el.remove(); });
    row.cells[0].textContent = n + 1;
    var nameCell = row.querySelector(".mrp-name");
    if (nameCell) nameCell.textContent = "";
    table.tBodies[0].appendChild(row);
    total.value = n + 1;
  });
})();
