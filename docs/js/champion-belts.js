export function championBelts(fighterId, division, titles) {
  return titles.filter((title) => title.fighter_id === fighterId &&
    (division === "p4p" || title.division === division)).map((title) => {
    const label = `Current ${title.division_name}${title.kind === "interim" ? " interim" : ""} champion`;
    return `<span class="champion-belt${title.kind === "interim" ? " champion-belt-interim" : ""}" role="img" aria-label="${label}" title="${label}">
      <svg viewBox="0 0 32 18" aria-hidden="true"><path d="M1 5h7l3-3h10l3 3h7v8h-7l-3 3H11l-3-3H1Z" fill="currentColor"/>
      <path d="M12 5h8v8h-8zM4 8h3v2H4zm21 0h3v2h-3z" fill="#30240c"/><path d="m16 6 2 3-2 3-2-3z" fill="currentColor"/></svg></span>`;
  }).join("");
}
