import { fetchJSON, formatDelta, formatResult } from "./common.js?v=2";

const HOVER_DELAY = 2000;
// Older exports omit method multipliers from meta.json.
const LEGACY_RESULT_MULTIPLIERS = {
  "ko/tko": 1.3, sub: 1.3, ud: 1, sd: 0.7, md: 0.8, dq: 1, draw: 0.5,
};

export async function resolveFightCalculation(fight, fighterId, model, loadOpponent) {
  if (fight.elo_calculation) return fight;
  const opponent = await loadOpponent(fight.opponent_id);
  const matches = opponent.fights.filter((other) =>
    other.opponent_id === fighterId && other.date === fight.date &&
    other.weight_class === fight.weight_class && other.result === fight.result &&
    other.outcome !== fight.outcome
  );
  if (matches.length !== 1) throw new Error("Could not identify the opponent's fight.");
  const other = matches[0];
  const winner = fight.outcome === "W" ? fight : other;
  const loser = fight.outcome === "W" ? other : fight;
  const calculation = {
    base_k: model.BASE_K_FACTOR,
    result_multiplier: (model.RESULT_MULTIPLIERS || LEGACY_RESULT_MULTIPLIERS)[fight.result],
    loss_multiplier: model.LOSS_MULTIPLIER,
    winner_p4p: winner.p4p_before,
    loser_p4p: loser.p4p_before,
    winner_div: winner.div_before,
    loser_div: loser.div_before,
  };
  if (!Object.values(calculation).every(Number.isFinite)) {
    throw new Error("Missing Elo calculation inputs.");
  }
  return { ...fight, elo_calculation: { ...calculation, rounded_inputs: true } };
}

export function eloDeltaMarkup(fight, rating) {
  const delta = formatDelta(fight[`${rating}_delta`]);
  const label = rating === "p4p" ? "P4P" : "divisional";
  return `<button type="button" class="elo-delta-trigger" data-elo-rating="${rating}"
    aria-label="${label} Elo change ${delta}. Hover or focus for 2 seconds to see the calculation.">${delta}</button>`;
}

function number(value) {
  return `<mn>${Number(value.toFixed(6))}</mn>`;
}

function expectedFormula(fighter, opponent) {
  return `<mfrac><mn>1</mn><mrow><mn>1</mn><mo>+</mo><msup><mn>10</mn>
    <mfrac><mrow>${opponent}<mo>−</mo>${fighter}</mrow><mn>400</mn></mfrac>
    </msup></mrow></mfrac>`;
}

function changeFormula(k, method, penalty, score, expected) {
  return `<mrow><mstyle class="elo-term-k">${k}</mstyle><mo>×</mo>
    <mstyle class="elo-term-method">${method}</mstyle><mo>×</mo>
    <mstyle class="elo-term-penalty">${penalty}</mstyle><mo>×</mo>
    <mo>(</mo>${score}<mo>−</mo>${expected}<mo>)</mo></mrow>`;
}

export function formulaMarkup(fight, rating) {
  const inputs = fight.elo_calculation;
  const winner = fight.outcome === "W";
  const fighter = inputs[`${winner ? "winner" : "loser"}_${rating}`];
  const opponent = inputs[`${winner ? "loser" : "winner"}_${rating}`];
  const score = winner ? 1 : 0;
  const penalty = winner ? 1 : inputs.loss_multiplier;
  const expected = 1 / (1 + 10 ** ((opponent - fighter) / 400));

  return `<div class="elo-formula-scroll"><div class="elo-formula-grid">
    <div class="elo-formula-heading">Formula</div>
    <div class="elo-formula-heading">This fight</div>
    <div class="elo-equation">
      <span class="elo-equation-label">Expected score</span>
      <math display="block"><mi>E</mi><mo>=</mo>${expectedFormula("<msub><mi>R</mi><mtext>fighter</mtext></msub>", "<msub><mi>R</mi><mtext>opponent</mtext></msub>")}</math>
    </div>
    <div class="elo-equation">
      <span class="elo-equation-label">Pre-fight ratings</span>
      <math display="block">${expectedFormula(number(fighter), number(opponent))}</math>
    </div>
    <div class="elo-equation">
      <span class="elo-equation-label">Elo change</span>
      <math display="block"><mi>Δ</mi><mo>=</mo>${changeFormula("<mi>K</mi>", "<mi>M</mi>", "<mi>L</mi>", "<mi>S</mi>", "<mi>E</mi>")}</math>
    </div>
    <div class="elo-equation">
      <span class="elo-equation-label">Values substituted</span>
      <math display="block">${changeFormula(number(inputs.base_k), number(inputs.result_multiplier), number(penalty), number(score), number(expected))}</math>
    </div>
  </div></div>
  <dl class="elo-formula-key">
    <div><dt class="elo-term-k">K</dt><dd>Base K factor</dd></div>
    <div><dt class="elo-term-method">M</dt><dd>Method multiplier · ${formatResult(fight.result)}</dd></div>
    <div><dt class="elo-term-penalty">L</dt><dd>Loss penalty · ${winner ? "1 for a win" : `${inputs.loss_multiplier} for a loss`}</dd></div>
    <div><dt>S</dt><dd>Score · ${score} for a ${winner ? "win" : "loss"}</dd></div>
    <div><dt>E</dt><dd>Expected score before the fight</dd></div>
    <div><dt>R</dt><dd>Rating before the fight</dd></div>
  </dl>
  <p class="elo-formula-note">${inputs.rounded_inputs
    ? "Uses the saved pre-fight ratings, rounded to 2 decimals; calculations may differ slightly due to rounding."
    : "Inputs shown to 6 decimal places."} Scroll sideways on smaller screens.</p>`;
}

export function setupEloTooltips(tbody, fights, fighterId, model) {
  // Keep the component styled even when the page or shared stylesheet is cached.
  let stylesheet = document.getElementById("elo-tooltip-styles");
  if (!stylesheet) {
    stylesheet = document.createElement("link");
    stylesheet.id = "elo-tooltip-styles";
    stylesheet.rel = "stylesheet";
    document.head.append(stylesheet);
  }
  stylesheet.href = new URL("../css/elo-tooltip.css?v=1", import.meta.url).href;

  const tooltip = document.createElement("div");
  tooltip.id = "elo-formula-tooltip";
  tooltip.className = "elo-formula-tooltip";
  tooltip.setAttribute("role", "tooltip");
  tooltip.hidden = true;
  document.body.append(tooltip);

  let activeTrigger = null;
  let openTimer = null;
  let closeTimer = null;
  let generation = 0;
  const opponents = new Map();

  function loadOpponent(id) {
    if (!opponents.has(id)) {
      opponents.set(id, fetchJSON(`fighters/${id}.json`).catch((error) => {
        opponents.delete(id);
        throw error;
      }));
    }
    return opponents.get(id);
  }

  function hide() {
    generation += 1;
    clearTimeout(openTimer);
    clearTimeout(closeTimer);
    activeTrigger?.removeAttribute("aria-describedby");
    activeTrigger = null;
    tooltip.hidden = true;
  }

  function position() {
    const anchor = activeTrigger.getBoundingClientRect();
    const gap = 10;
    const margin = 12;
    const width = tooltip.offsetWidth;
    const height = tooltip.offsetHeight;
    tooltip.style.left = `${Math.max(margin, Math.min(anchor.right - width, window.innerWidth - width - margin))}px`;
    const below = anchor.bottom + gap;
    const top = below + height <= window.innerHeight - margin
      ? below
      : anchor.top - height - gap;
    tooltip.style.top = `${Math.max(margin, Math.min(top, window.innerHeight - height - margin))}px`;
  }

  function schedule(trigger) {
    clearTimeout(closeTimer);
    if (activeTrigger === trigger && !tooltip.hidden) return;
    hide();
    activeTrigger = trigger;
    openTimer = setTimeout(async () => {
      const request = generation;
      const fight = fights[Number(trigger.closest("tr").dataset.fightIndex)];
      const rating = trigger.dataset.eloRating;
      tooltip.innerHTML = `<p class="elo-formula-title"></p><p class="elo-formula-context"></p><div class="elo-formula-content">Loading calculation…</div>`;
      tooltip.querySelector(".elo-formula-title").textContent =
        `${rating === "p4p" ? "P4P" : fight.weight_class_name} Elo calculation`;
      tooltip.querySelector(".elo-formula-context").textContent =
        `vs ${fight.opponent_name} · ${fight.date}`;
      trigger.setAttribute("aria-describedby", tooltip.id);
      tooltip.hidden = false;
      position();
      try {
        const resolved = await resolveFightCalculation(fight, fighterId, model, loadOpponent);
        if (generation !== request) return;
        tooltip.querySelector(".elo-formula-content").innerHTML = formulaMarkup(resolved, rating);
      } catch {
        if (generation !== request) return;
        tooltip.querySelector(".elo-formula-content").textContent =
          "Could not load the calculation. Hover or focus the change again to retry.";
      }
      position();
    }, HOVER_DELAY);
  }

  function leave() {
    clearTimeout(openTimer);
    // Allow the pointer to cross the gap and read or scroll the popup.
    closeTimer = setTimeout(hide, 180);
  }

  tbody.querySelectorAll(".elo-delta-trigger").forEach((trigger) => {
    trigger.addEventListener("pointerenter", (event) => {
      if (event.pointerType !== "touch") schedule(trigger);
    });
    trigger.addEventListener("pointerleave", () => {
      if (activeTrigger === trigger && document.activeElement !== trigger) leave();
    });
    trigger.addEventListener("focus", () => schedule(trigger));
    trigger.addEventListener("blur", () => {
      if (activeTrigger === trigger) hide();
    });
    trigger.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "touch") schedule(trigger);
    });
    trigger.addEventListener("pointerup", (event) => {
      if (event.pointerType === "touch" && tooltip.hidden) hide();
    });
    trigger.addEventListener("pointercancel", hide);
  });

  tooltip.addEventListener("pointerenter", () => clearTimeout(closeTimer));
  tooltip.addEventListener("pointerleave", leave);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hide();
  });
  document.addEventListener("pointerdown", (event) => {
    if (!tooltip.contains(event.target) && event.target !== activeTrigger) hide();
  });
  document.addEventListener("scroll", (event) => {
    if (tooltip.contains(event.target)) return;
    // Hovering or focusing an off-screen change can scroll it into view.
    const trigger = activeTrigger;
    const stillOnTrigger = trigger?.matches(":hover") || trigger === document.activeElement;
    const restart = tooltip.hidden && stillOnTrigger;
    hide();
    if (restart) schedule(trigger);
  }, true);
  window.addEventListener("resize", hide);
  window.addEventListener("blur", hide);
}
