(function () {
  var dataNode = document.getElementById("award-data");
  var awards = dataNode ? JSON.parse(dataNode.textContent) : [];

  function daysUntil(iso, now) {
    if (!iso) return null;
    var parts = iso.split("-");
    var target = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    var start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    return Math.round((target - start) / 86400000);
  }

  function phrase(days, kind) {
    if (kind === "rolling") return "Rolling";
    if (kind === "school") return "School sets it";
    if (kind === "none" || days === null || days === undefined) return "No single date";
    var prefix = kind === "priority" ? "Priority in " : "";
    if (days === 0) return kind === "priority" ? "Priority today" : "Due today";
    if (days === 1) return prefix + "1 day";
    return prefix + days + " days";
  }

  function paintCountdowns(now) {
    document.querySelectorAll("[data-countdown]").forEach(function (node) {
      var iso = node.getAttribute("data-countdown");
      var kind = node.getAttribute("data-kind") || "deadline";
      var days = daysUntil(iso, now);
      if (days !== null && days < 0) {
        node.textContent = "Date passed";
        return;
      }
      node.textContent = phrase(days, iso ? kind : kind);
    });
  }

  function cardMatches(card, query) {
    var text = (card.getAttribute("data-text") || "").toLowerCase();
    if (query.q && text.indexOf(query.q) === -1) return false;
    if (query.state) {
      var states = (card.getAttribute("data-states") || "").split(",");
      if (states.indexOf("ALL") === -1 && states.indexOf(query.state) === -1) return false;
    }
    if (query.grade && (card.getAttribute("data-grades") || "").split(",").indexOf(query.grade) === -1) return false;
    if (query.field && (card.getAttribute("data-fields") || "").split(",").indexOf(query.field) === -1) return false;
    if (query.tag && (card.getAttribute("data-tags") || "").split(",").indexOf(query.tag) === -1) return false;
    var amount = card.getAttribute("data-amount");
    var max = amount === "" ? null : Number(amount);
    if (query.amount === "under-5000" && !(max !== null && max < 5000)) return false;
    if (query.amount === "mid" && !(max !== null && max >= 5000 && max <= 10000)) return false;
    if (query.amount === "over-10000" && !(max !== null && max > 10000)) return false;
    if (query.amount === "varies" && max !== null) return false;
    var iso = card.getAttribute("data-deadline") || "";
    var days = iso ? daysUntil(iso, query.now) : null;
    if (query.when === "dated" && !iso) return false;
    if (query.when === "rolling" && card.getAttribute("data-kind") !== "rolling") return false;
    if (query.when === "week" && !(days !== null && days >= 0 && days <= 6)) return false;
    if (query.when === "month") {
      if (days === null || days < 0) return false;
      var end = new Date(query.now.getFullYear(), query.now.getMonth() + 1, 0);
      var target = new Date(iso + "T00:00:00");
      if (target > end) return false;
    }
    if (query.when === "30" && !(days !== null && days >= 0 && days <= 30)) return false;
    if (query.day && iso !== query.day) return false;
    return true;
  }

  function readQuery(form, now) {
    var data = new FormData(form);
    return {
      q: (data.get("q") || "").toString().trim().toLowerCase(),
      state: (data.get("state") || "").toString(),
      grade: (data.get("grade") || "").toString(),
      field: (data.get("field") || "").toString(),
      tag: (data.get("tag") || "").toString(),
      amount: (data.get("amount") || "").toString(),
      when: (data.get("when") || "").toString(),
      sort: (data.get("sort") || "closest").toString(),
      now: now,
      day: ""
    };
  }

  function applyFilters() {
    var form = document.getElementById("filters");
    var list = document.getElementById("award-list");
    if (!form || !list) return;
    var now = new Date();
    var query = readQuery(form, now);
    var cards = Array.prototype.slice.call(list.querySelectorAll(".award"));
    cards.forEach(function (card) {
      card.classList.toggle("hidden", !cardMatches(card, query));
    });
    var visible = cards.filter(function (card) { return !card.classList.contains("hidden"); });
    visible.sort(function (a, b) {
      if (query.sort === "amount") {
        var aa = a.getAttribute("data-amount");
        var bb = b.getAttribute("data-amount");
        var an = aa === "" ? -1 : Number(aa);
        var bn = bb === "" ? -1 : Number(bb);
        return bn - an;
      }
      if (query.sort === "name") {
        return (a.getAttribute("data-name") || "").localeCompare(b.getAttribute("data-name") || "");
      }
      var ad = a.getAttribute("data-deadline") || "9999-99-99";
      var bd = b.getAttribute("data-deadline") || "9999-99-99";
      return ad.localeCompare(bd);
    });
    visible.forEach(function (card) { list.appendChild(card); });
    cards.filter(function (card) { return card.classList.contains("hidden"); }).forEach(function (card) {
      list.appendChild(card);
    });
    var count = document.getElementById("result-count");
    if (count) count.textContent = visible.length + (visible.length === 1 ? " award" : " awards");
    paintCountdowns(now);
  }

  var form = document.getElementById("filters");
  if (form) {
    var params = new URLSearchParams(window.location.search);
    ["q", "state", "grade", "field", "tag", "amount", "when", "sort"].forEach(function (key) {
      if (params.get(key) && form.elements[key]) form.elements[key].value = params.get(key);
    });
    form.addEventListener("input", applyFilters);
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      applyFilters();
    });
    applyFilters();
  } else {
    paintCountdowns(new Date());
  }

  document.querySelectorAll("[data-test-button]").forEach(function (button) {
    button.addEventListener("click", function () {
      var note = document.getElementById(button.getAttribute("data-test-button"));
      if (note) note.hidden = false;
    });
  });

  document.querySelectorAll(".day button").forEach(function (button) {
    button.addEventListener("click", function () {
      var day = button.getAttribute("data-day");
      var formEl = document.getElementById("filters");
      if (!formEl || !day) return;
      if (formEl.elements.when) formEl.elements.when.value = "dated";
      applyFilters();
      var list = document.getElementById("award-list");
      if (!list) return;
      list.querySelectorAll(".award").forEach(function (card) {
        if (card.getAttribute("data-deadline") !== day) card.classList.add("hidden");
      });
      var visible = list.querySelectorAll(".award:not(.hidden)").length;
      var count = document.getElementById("result-count");
      if (count) count.textContent = visible + (visible === 1 ? " award on this day" : " awards on this day");
    });
  });
})();
