import { fetchJSON, fighterPageUrl } from "./common.js?v=3";
import { championBelts } from "./champion-belts.js?v=1";

let meta = null;
let rankings = null;
let fightersIndex = null;
let currentMode = "current";
let champions = [];

async function init() {
  try {
    let titleholders;
    [meta, rankings, fightersIndex, titleholders] = await Promise.all([
      fetchJSON("meta.json"),
      fetchJSON("rankings.json?v=4"),
      fetchJSON("fighters_index.json"),
      fetchJSON("champions.json").catch(() => ({ titles: [] })),
    ]);
    champions = titleholders.titles;
    renderRankings();
    setupModeSwitch();
    setupSearch();
    document.getElementById("ref-date").textContent = meta.latest_fight_date || rankings.reference_date;
  } catch (err) {
    document.getElementById("app").innerHTML =
      `<div class="error">Failed to load rankings data. Please refresh and try again.</div>`;
    console.error(err);
  }
}

function renderRankings() {
  const modeData = rankings[currentMode];

  const modeSubtitles = {
    current: `Fought in that division within ${meta.inactivity_years_current_mode} years · P4P: any division`,
    historical: "All fighters at their latest Elo (no inactivity filter)",
    peak: "All fighters ranked by the highest Elo they ever reached",
  };
  document.getElementById("mode-subtitle").textContent = modeSubtitles[currentMode];

  const grid = document.getElementById("division-grid");
  grid.innerHTML = meta.divisions
    .map((division) => {
      const entries = modeData[division.code] || [];
      const rows =
        entries.length === 0
          ? `<li class="mini-empty">No ranked fighters</li>`
          : entries
              .map(
                (entry) => `
            <li class="rank-${entry.rank}">
              <span class="mini-rank">#${entry.rank}</span>
              <span class="rank-fighter"><a class="fighter-link" href="${fighterPageUrl(entry.fighter_id)}">${entry.name}</a>${championBelts(entry.fighter_id, division.code, champions)}</span>
              <span class="elo-score">${entry.elo.toFixed(2)}</span>
            </li>`
              )
              .join("");
      return `
      <section class="division-card">
        <header class="division-card-header">${division.name}</header>
        <ol class="mini-rank-list">${rows}</ol>
      </section>`;
    })
    .join("");
}

function setupModeSwitch() {
  const toggle = document.getElementById("mode-toggle");
  const options = toggle.querySelectorAll(".mode-option");

  function update() {
    toggle.classList.toggle("is-historical", currentMode === "historical");
    toggle.classList.toggle("is-peak", currentMode === "peak");
    options.forEach((btn) => {
      const active = btn.dataset.mode === currentMode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });
  }

  options.forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.mode === currentMode) return;
      currentMode = btn.dataset.mode;
      update();
      renderRankings();
    });
  });

  update();
}

function setupSearch() {
  const input = document.getElementById("fighter-search");
  const results = document.getElementById("search-results");

  input.addEventListener("input", () => {
    const query = input.value.trim().toLowerCase();
    if (query.length < 2) {
      results.classList.remove("visible");
      results.innerHTML = "";
      return;
    }

    const matches = fightersIndex
      .filter((f) => f.name.toLowerCase().includes(query))
      .slice(0, 12);

    if (matches.length === 0) {
      results.innerHTML = `<div style="padding:0.5rem 0.75rem;color:var(--muted)">No matches</div>`;
    } else {
      results.innerHTML = matches
        .map((f) => `<a href="${fighterPageUrl(f.id)}">${f.name}</a>`)
        .join("");
    }
    results.classList.add("visible");
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search-box")) {
      results.classList.remove("visible");
    }
  });
}

init();
