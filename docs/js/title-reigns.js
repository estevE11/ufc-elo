export const TITLE_GOLD = "#ffcf3f";
export const RANK_RED = "#d20a0a";

export function championshipMonths(history, reigns, fighterId, division, latestFightDate) {
  const relevant = reigns.filter((r) => r.fighter_id === fighterId &&
    (division === "p4p" || r.division === division));
  return history.map((point) => {
    const [year, month] = point.date.split("-").map(Number);
    const monthEnd = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
    const asOf = latestFightDate && latestFightDate < monthEnd ? latestFightDate : monthEnd;
    return relevant.some((r) => r.start <= asOf && (!r.end || asOf < r.end));
  });
}
