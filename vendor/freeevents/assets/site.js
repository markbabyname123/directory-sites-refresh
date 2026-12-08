(function () {
  const CATEGORIES = {
    festivals: "Festivals",
    music: "Music",
    "family-kids": "Family and kids",
    "outdoors-parks": "Outdoors and parks",
    "museums-free-days": "Museums free days",
    "library-programs": "Library programs",
    "farmers-markets": "Farmers markets",
    "holiday-events": "Holiday events",
  };

  function isoDay(date) {
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return date.getFullYear() + "-" + month + "-" + day;
  }

  function weekendDates(day) {
    const copy = new Date(day.getFullYear(), day.getMonth(), day.getDate());
    if (copy.getDay() === 0) return [isoDay(copy)];
    const saturday = new Date(copy);
    saturday.setDate(copy.getDate() + ((6 - copy.getDay()) % 7));
    const sunday = new Date(saturday);
    sunday.setDate(saturday.getDate() + 1);
    return [isoDay(saturday), isoDay(sunday)];
  }

  function addDays(day, count) {
    const next = new Date(day.getFullYear(), day.getMonth(), day.getDate());
    next.setDate(next.getDate() + count);
    return next;
  }

  function prunePast(root) {
    const now = Date.now();
    (root || document).querySelectorAll("[data-end]").forEach(function (node) {
      const end = Date.parse(node.getAttribute("data-end"));
      if (Number.isFinite(end) && end <= now) node.remove();
    });
    document.querySelectorAll("[data-listing]").forEach(function (listing) {
      const cards = listing.querySelectorAll(".card");
      const empty = listing.querySelector("[data-empty]");
      const count = listing.querySelector("[data-count]");
      if (count) count.textContent = String(cards.length);
      if (empty) empty.hidden = cards.length !== 0;
    });
  }

  function cardHtml(event) {
    const online = event.online ? " · Online" : "";
    return (
      '<article class="card" data-end="' + escapeAttr(event.end) + '" data-start="' + escapeAttr(event.start) + '">' +
      '<a class="card-link" href="/' + escapeAttr(event.path) + '">' +
      '<p class="date-badge"><span class="dow">' + escapeHtml(event.dow) + '</span><span class="dom">' + escapeHtml(event.dom) + '</span><span class="mon">' + escapeHtml(event.mon) + "</span></p>" +
      "<div><p class=\"kicker\">" + escapeHtml(CATEGORIES[event.category] || "Event") + " · " + escapeHtml(event.city) + ", " + escapeHtml(event.state) + online + "</p>" +
      "<h3>" + escapeHtml(event.title) + "</h3>" +
      "<p>" + escapeHtml(event.venue) + " · " + escapeHtml(event.timeLabel) + "</p>" +
      '<p class="source-line">' + escapeHtml(event.source) + " · Checked " + escapeHtml(event.updated) + "</p></div></a></article>"
    );
  }

  function escapeHtml(value) {
    return String(value || "").replace(/[&<>"']/g, function (char) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char];
    });
  }

  function escapeAttr(value) {
    return escapeHtml(value);
  }

  let indexPromise = null;
  function loadIndex() {
    if (!indexPromise) {
      indexPromise = fetch("/events.json", { headers: { Accept: "application/json" } }).then(function (response) {
        if (!response.ok) throw new Error("events.json " + response.status);
        return response.json();
      });
    }
    return indexPromise;
  }

  function selectedCategory() {
    const pressed = document.querySelector(".pills button[aria-pressed='true']");
    return pressed ? pressed.getAttribute("data-category") || "" : "";
  }

  function renderMatches(events) {
    const listing = document.querySelector("[data-home-results]");
    if (!listing) return;
    const grid = listing.querySelector(".results");
    const note = document.querySelector("[data-filter-note]");
    const limit = 48;
    const visible = events.slice(0, limit);
    grid.innerHTML = visible.map(cardHtml).join("");
    if (note) {
      if (!events.length) {
        note.textContent = "No free events match. Try another city, date, or category.";
      } else if (events.length > limit) {
        note.textContent = "Showing " + limit + " of " + events.length + " matches. Open a city page for the full list.";
      } else {
        note.textContent = events.length + (events.length === 1 ? " match." : " matches.");
      }
    }
    prunePast(listing);
  }

  function applyFilters(events) {
    const query = (document.getElementById("q").value || "").trim().toLowerCase();
    const when = document.getElementById("when").value;
    const state = document.getElementById("state").value;
    const category = selectedCategory();
    const today = new Date();
    const todayIso = isoDay(today);
    const weekend = weekendDates(today);
    const weekEnd = isoDay(addDays(today, 6));
    const matches = events.filter(function (event) {
      if (Date.parse(event.end) <= Date.now()) return false;
      const day = String(event.start).slice(0, 10);
      if (state && event.stateSlug !== state) return false;
      if (category && event.category !== category) return false;
      if (when === "today" && day !== todayIso) return false;
      if (when === "weekend" && weekend.indexOf(day) === -1) return false;
      if (when === "week" && (day < todayIso || day > weekEnd)) return false;
      if (query && event.haystack.indexOf(query) === -1) return false;
      return true;
    });
    renderMatches(matches);
  }

  function bindHome() {
    const form = document.getElementById("filters");
    if (!form) return;
    const status = document.querySelector("[data-filter-note]");
    function run() {
      if (status) status.textContent = "Updating the list.";
      loadIndex().then(function (events) {
        applyFilters(events);
      }).catch(function () {
        if (status) status.textContent = "Live filters could not load. The listings below are the latest published set.";
      });
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      run();
    });
    form.addEventListener("input", run);
    document.querySelectorAll(".pills button").forEach(function (button) {
      button.addEventListener("click", function () {
        document.querySelectorAll(".pills button").forEach(function (other) {
          other.setAttribute("aria-pressed", other === button ? "true" : "false");
        });
        run();
      });
    });
    const params = new URLSearchParams(location.search);
    if (params.get("q")) document.getElementById("q").value = params.get("q");
    if (params.get("when")) document.getElementById("when").value = params.get("when");
    if (params.get("state")) document.getElementById("state").value = params.get("state");
    const category = params.get("category");
    if (category) {
      document.querySelectorAll(".pills button").forEach(function (button) {
        button.setAttribute("aria-pressed", button.getAttribute("data-category") === category ? "true" : "false");
      });
    }
    if ([...params.keys()].length) run();
  }

  function bindStore(formId, storeKey, renderId) {
    const form = document.getElementById(formId);
    if (!form) return;
    const box = document.getElementById(renderId);
    function read() {
      try {
        return JSON.parse(localStorage.getItem(storeKey) || "[]");
      } catch (error) {
        return [];
      }
    }
    function write(rows) {
      localStorage.setItem(storeKey, JSON.stringify(rows));
      draw(rows);
    }
    function draw(rows) {
      if (!box) return;
      if (!rows.length) {
        box.innerHTML = "<p class=\"muted\">Nothing stored in this browser.</p>";
        return;
      }
      box.innerHTML = rows.map(function (row, index) {
        const bits = Object.keys(row).filter(function (key) {
          return key !== "status";
        }).map(function (key) {
          return "<div><strong>" + escapeHtml(key) + ":</strong> " + escapeHtml(row[key]) + "</div>";
        }).join("");
        return "<article><p class=\"kicker\">Pending moderation · test mode</p>" + bits +
          "<p><button type=\"button\" data-remove=\"" + index + "\">Remove from this browser</button></p></article>";
      }).join("");
      box.querySelectorAll("[data-remove]").forEach(function (button) {
        button.addEventListener("click", function () {
          const rowsNow = read();
          rowsNow.splice(Number(button.getAttribute("data-remove")), 1);
          write(rowsNow);
        });
      });
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      const data = { status: "pending", stored: new Date().toISOString() };
      new FormData(form).forEach(function (value, key) {
        data[key] = String(value).trim();
      });
      if (form.id === "submit-form" && data.confirm !== "yes") {
        alert("Confirm that the event is free and in the United States.");
        return;
      }
      const rows = read();
      rows.unshift(data);
      write(rows.slice(0, 50));
      form.reset();
      const note = form.querySelector("[data-saved]");
      if (note) note.hidden = false;
    });
    draw(read());
  }

  function bindNewsletter() {
    document.querySelectorAll("[data-newsletter]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        const email = new FormData(form).get("email");
        const rows = JSON.parse(localStorage.getItem("freeevents.newsletter.v1") || "[]");
        rows.unshift({ email: String(email || "").trim(), stored: new Date().toISOString(), status: "test" });
        localStorage.setItem("freeevents.newsletter.v1", JSON.stringify(rows.slice(0, 20)));
        const note = form.querySelector("[data-saved]");
        if (note) note.hidden = false;
        form.reset();
      });
    });
  }

  prunePast(document);
  bindHome();
  bindStore("submit-form", "freeevents.moderation.v1", "moderation-queue");
  bindStore("correction-form", "freeevents.corrections.v1", "correction-queue");
  bindNewsletter();
})();
